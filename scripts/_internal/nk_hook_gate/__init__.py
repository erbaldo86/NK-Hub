# -*- coding: utf-8 -*-
"""Submoduli interni, core_env, CommandContext e mappa export lazy per HookGateV2 (pure stdlib)."""

from __future__ import annotations

import os
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple


def _extend_subpkg_path(pkg_path: list[str], pkg_name: str) -> list[str]:
    """Estende __path__ del sottopacchetto usando os.path e sys.path senza pkgutil."""
    rel = os.path.join(*pkg_name.split("."))
    out = list(pkg_path)
    for entry in sys.path:
        if isinstance(entry, str) and os.path.isdir(entry):
            cand = os.path.join(entry, rel)
            if os.path.isdir(cand) and cand not in out:
                out.append(cand)
    return out


__path__ = _extend_subpkg_path(__path__, __name__)

_IS_WIN = (os.name == "nt") or (sys.platform == "win32")


def _resolve_scripts_dir_str(anchor: str = "") -> str:
    """Risolve la directory scripts risalendo dal file corrente con solo os.path."""
    cur = os.path.realpath(anchor or __file__)
    while True:
        parent = os.path.dirname(cur)
        if os.path.basename(cur) == "scripts":
            return cur
        if parent == cur:
            break
        cur = parent
    return os.path.dirname(os.path.realpath(anchor or __file__))


def _resolve_hub_root_from_scripts(scripts_dir: str) -> str:
    parent = os.path.dirname(scripts_dir)
    if os.path.basename(parent) == ".staging":
        return os.path.dirname(parent)
    grand = os.path.dirname(parent)
    if os.path.basename(grand) == "lanes" and os.path.basename(os.path.dirname(grand)) == ".staging":
        return os.path.dirname(os.path.dirname(grand))
    return parent


_SCRIPT_DIR = _resolve_scripts_dir_str()
_HUB_ROOT = _resolve_hub_root_from_scripts(_SCRIPT_DIR)
_WORKSPACE_ROOT = _HUB_ROOT

_RETRY_WINERRORS = frozenset((5, 32, 33))
_REPARSE_ATTR_MASK = 0x0400
_DELEGATION_TOOLS = ("invoke_subagent", "define_subagent", "send_message", "swarm")
_READ_ONLY_TOOLS = (
    "read_file", "view_file", "view_file_outline", "view_code_item",
    "list_dir", "find_by_name", "grep_search", "list_resources", "read_resource",
)
_READ_ONLY_TOOLS_SET = frozenset(_READ_ONLY_TOOLS)
_STREAK_EXEMPT_TOOLS = _READ_ONLY_TOOLS_SET | frozenset(("ask_question", "manage_task"))
_SAFE_READONLY_UNSAFE_ARG_KEYS = frozenset((
    "CommandLine", "command_line", "command", "cmd", "Content", "content", "CodeContent", "code_content",
    "Replacement", "replacement", "ReplacementContent", "replacement_content", "ReplacementChunks", "replacement_chunks",
    "new_string", "new_str", "ServerName", "server_name", "serverName", "ToolName", "mcp_tool_name", "mcpToolName",
))

_LEAF_CALLER_EXACT_LOW = frozenset((
    "nk-arch-specifier", "nk-specifier-agent", "nk-builder-agent",
    "nk-security-dast-auditor", "nk-rsi-auditor", "nk-scribe-agent", "leaf", "subagent", "leaf_subagent",
))
_ORCHESTRATOR_CALLER_LOW = frozenset(("nk-orchestrator", "orchestrator-direct", "orchestrator", "main", "main_agent", "dom-01"))
_LEAF_BOOL_KEYS = ("is_subagent", "isSubagent", "leaf_subagent", "leafSubagent")
_LEAF_NAME_KEYS = (
    "agent_name", "agentName", "subagent_name", "subagentName", "caller_agent", "callerAgent",
    "agent_role", "agentRole", "agent_type", "agentType", "caller_name", "callerName",
    "source_agent", "sourceAgent", "caller", "agent", "sender",
)
_LEAF_SCOPED_ROLE_KEYS = ("name", "Name", "role", "Role")
_LEAF_ROLE_CONTAINERS = frozenset(("agent", "caller", "subagent"))
_LEAF_NON_BOOL_FALSE = frozenset(("false", "0", "no", "none", "off", ""))
_LEAF_SCOPE_KEYS = ("context", "caller", "agent", "metadata", "toolCall", "tool_call", "subagent")
_LEAF_ID_KEYS = ("subagent_id", "subagentId", "parent_agent", "parentAgent", "parent_conversation_id", "parentConversationId")
_LEAF_DOMAINS = frozenset(("DOM-02", "DOM-03", "DOM-04", "DOM-05"))


def _has_leaf_marker_in_dict(d: Dict[str, Any]) -> bool:
    for b_key in _LEAF_BOOL_KEYS:
        b_val = d.get(b_key)
        if b_val is True or (isinstance(b_val, str) and b_val.strip().lower() == "true"):
            return True
    sub_val = d.get("subagent")
    if sub_val is True:
        return True
    if isinstance(sub_val, str):
        s_low = sub_val.strip().lower()
        return s_low not in _LEAF_NON_BOOL_FALSE and s_low not in _ORCHESTRATOR_CALLER_LOW
    return False


def _matches_leaf_name_str(n_val: Any) -> bool:
    if not isinstance(n_val, str):
        return False
    n_low = n_val.strip().lower()
    return n_low in _LEAF_CALLER_EXACT_LOW or (n_low.startswith(("nk-", "autopilot-")) and n_low not in _ORCHESTRATOR_CALLER_LOW)


def _dict_indicates_leaf_subagent(d: Dict[str, Any], *, in_role_container: bool = False) -> bool:
    if _has_leaf_marker_in_dict(d):
        return True
    if any(isinstance(v := d.get(k), str) and bool(v.strip()) for k in _LEAF_ID_KEYS):
        return True
    dom_val = d.get("domain_id") or d.get("domainId")
    if isinstance(dom_val, str) and dom_val.strip().upper() in _LEAF_DOMAINS:
        return True
    name_keys = _LEAF_NAME_KEYS + (_LEAF_SCOPED_ROLE_KEYS if in_role_container else ())
    return any(_matches_leaf_name_str(d.get(k)) for k in name_keys)


def _collect_nested_scopes(root_payload: Dict[str, Any], max_depth: int = 3) -> List[Tuple[Dict[str, Any], bool]]:
    queue: List[Tuple[Dict[str, Any], bool, int]] = [(root_payload, False, 0)]
    seen_ids: set[int] = set()
    out: List[Tuple[Dict[str, Any], bool]] = []
    while queue:
        cur, in_role, depth = queue.pop(0)
        if id(cur) in seen_ids:
            continue
        seen_ids.add(id(cur))
        out.append((cur, in_role))
        if depth >= max_depth:
            continue
        for key in _LEAF_SCOPE_KEYS:
            sub = cur.get(key)
            if isinstance(sub, dict):
                queue.append((sub, in_role or key in _LEAF_ROLE_CONTAINERS, depth + 1))
    return out


def is_leaf_subagent_payload(payload: Any) -> bool:
    """True se il payload hook indica un chiamante sub-agente foglia (enforcement [CRIT-01])."""
    if not isinstance(payload, dict):
        return False
    return any(_dict_indicates_leaf_subagent(d, in_role_container=in_role) for d, in_role in _collect_nested_scopes(payload))


def _is_safe_conv_id(cid: object) -> bool:
    """Verifica che l'ID conversazione contenga 1-64 caratteri alfanumerici ASCII, '_' o '-'."""
    if not isinstance(cid, str) or not (1 <= len(cid) <= 64):
        return False
    return all(("a" <= ch <= "z") or ("A" <= ch <= "Z") or ("0" <= ch <= "9") or ch in ("_", "-") for ch in cid)


_PHANTOM_REMOVED_TOOLS = frozenset(("post_message", "search_web", "read_board", "swarm_wait", "schedule"))


def is_known_ro_or_delegation_tool(name: str) -> bool:
    """True se il nome tool corrisponde a un tool reale read-only, esente streak o di delegazione."""
    if not isinstance(name, str):
        return False
    norm = name.strip().lower()
    if not norm or norm in _PHANTOM_REMOVED_TOOLS:
        return False
    return norm in _READ_ONLY_TOOLS_SET or norm in _STREAK_EXEMPT_TOOLS or norm in _DELEGATION_TOOLS


_SHELL_HAZARD_CHARS = (";", "|", "&", "<", ">", "`", "$", "(", ")", "{", "}", "\n", "\r")
_QUOTE_HAZARD_TRIGGERS = (";", "|", "&", ">", "<", "$(", "(", ")", "`", "\n", "\r", "{", "}")
_TRAILING_BS_INTERPRETER_VERBS = frozenset((
    "python", "python3", "py", "pythonw", "pyw", "python3w",
    "powershell", "pwsh", "cmd", "%comspec%", "bash", "sh", "zsh", "dash", "ksh", "ash", "env",
    "node", "bun", "deno", "perl", "ruby", "php", "lua", "awk", "gawk", "sed",
    "wsl", "cscript", "wscript", "mshta", "iex", "icm", "invoke-expression", "invoke-command",
    "start-process", "saps", ".",
))
_WIN32_TRAILING_BS_PATH_RE = re.compile(r"^(?:[A-Za-z]:\\(?:[A-Za-z0-9_.\- /\\]*\\)?|[A-Za-z0-9_.][A-Za-z0-9_.\- /\\]*\\)$")


def _step_tbs_dquote(text: str, i: int, n: int, start: int, unq: List[str], saw_tbs: bool) -> Tuple[int, str, bool, bool]:
    ch = text[i]
    if ch == '"' and i + 1 < n and text[i + 1] == '"':
        if i > start and text[i - 1] == "\\":
            return i + 2, '"', True, False
        unq.append('"')
        return i + 2, '"', saw_tbs, True
    if ch == '"':
        is_tbs = saw_tbs or (i > start and text[i - 1] == "\\")
        nxt_i = i + 1
        glued = is_tbs and nxt_i < n and not text[nxt_i].isspace()
        return nxt_i, "", is_tbs, (not glued)
    unq.append(ch)
    return i + 1, '"', saw_tbs, True


def _step_tbs_squote(text: str, i: int, n: int, unq: List[str]) -> Tuple[int, str]:
    ch = text[i]
    if ch == "'" and i + 1 < n and text[i + 1] == "'":
        unq.append("'")
        return i + 2, "'"
    if ch == "'":
        return i + 1, ""
    unq.append(ch)
    return i + 1, "'"


def _consume_tbs_tok(text: str, i: int, n: int) -> Optional[Tuple[int, Tuple[str, str, bool], bool]]:
    start, in_q, was_q, unq, saw_tbs = i, "", False, [], False
    while i < n:
        if in_q == '"':
            i, in_q, saw_tbs, ok = _step_tbs_dquote(text, i, n, start, unq, saw_tbs)
            if not ok:
                return None
            continue
        if in_q == "'":
            i, in_q = _step_tbs_squote(text, i, n, unq)
            continue
        ch = text[i]
        if ch.isspace():
            break
        if ch in ('"', "'"):
            if ch == '"' and i > start and text[i - 1] == "\\":
                return None
            in_q, was_q, i = ch, True, i + 1
            continue
        unq.append(ch)
        i += 1
    if in_q:
        return None
    unq_s = "".join(unq)
    if saw_tbs and (unq_s.startswith("-") or not _WIN32_TRAILING_BS_PATH_RE.fullmatch(unq_s)):
        return None
    return i, (text[start:i], unq_s, was_q), saw_tbs


def _ps_scan_trailing_bs_tokens(text: str) -> Optional[List[Tuple[str, str, bool]]]:
    """Valida e tokenizza in PS-mode path Win32 con backslash finale tra doppi apici (5 invarianti)."""
    if '\\"' not in text or "$" in text or any(h in text for h in _QUOTE_HAZARD_TRIGGERS):
        return None
    tokens: List[Tuple[str, str, bool]] = []
    any_tbs, seen_tbs, i, n = False, False, 0, len(text)
    while i < n:
        while i < n and text[i].isspace():
            i += 1
        if i >= n:
            break
        tok_res = _consume_tbs_tok(text, i, n)
        if tok_res is None:
            return None
        i, tok, saw_tbs = tok_res
        if seen_tbs and (tok[2] or '"' in tok[0] or "'" in tok[0]):
            return None
        seen_tbs = seen_tbs or saw_tbs
        any_tbs = any_tbs or saw_tbs
        tokens.append(tok)
    if not tokens or not any_tbs:
        return None
    v_idx = _advance_inline_py_idx([u for _, u, _ in tokens])
    if v_idx >= len(tokens):
        return None
    verb = _norm_wrap_verb(tokens[v_idx][1])
    if not verb or verb in _TRAILING_BS_INTERPRETER_VERBS or _is_py_inline_verb(verb):
        return None
    return tokens


def _is_escaped_dquote_at(text: str, i: int, n: int) -> bool:
    return text[i] == "\\" and i + 1 < n and text[i + 1] == '"'


def _step_single_q_dquote(text: str, i: int, n: int) -> Tuple[int, bool]:
    step = 2 if (text[i] == "'" and i + 1 < n and text[i + 1] == "'") else 1
    return i + step, not (text[i] == "'" and step == 1)


def _advance_dquote_hazard_step(text: str, i: int, n: int, in_s: bool, ps_in_d: bool, px_in_d: bool) -> Tuple[int, bool, bool, bool, bool]:
    """Avanza di un passo lo stato quote duale PowerShell/POSIX restituendo eventuale divergenza."""
    ch = text[i]
    if in_s:
        nxt_i, nxt_s = _step_single_q_dquote(text, i, n)
        return nxt_i, nxt_s, ps_in_d, px_in_d, False
    if ch == "'" and not ps_in_d and not px_in_d:
        return i + 1, True, ps_in_d, px_in_d, False
    if _is_escaped_dquote_at(text, i, n):
        next_ps = not ps_in_d
        return i + 2, in_s, next_ps, px_in_d, bool(next_ps != px_in_d)
    if ch == '"':
        return i + 1, in_s, (not ps_in_d), (not px_in_d), False
    return i + 1, in_s, ps_in_d, px_in_d, bool((ps_in_d != px_in_d) and ch in _SHELL_HAZARD_CHARS)


def _has_ps_posix_dquote_hazard(text: str) -> bool:
    """Rileva ambiguità di quote \\\" salvo path Win32 con backslash finale verificati su 5 invarianti."""
    if '\\"' not in text:
        return False
    in_s, ps_in_d, px_in_d, i, n, diverged = False, False, False, 0, len(text), False
    while i < n:
        i, in_s, ps_in_d, px_in_d, step_div = _advance_dquote_hazard_step(text, i, n, in_s, ps_in_d, px_in_d)
        diverged = diverged or step_div
    if ps_in_d != px_in_d or diverged:
        return _ps_scan_trailing_bs_tokens(text) is None
    return False


def _scan_ansic_esc_squote(text: str, start: int, n: int) -> Tuple[int, bool]:
    j, saw_esc_sq = start, False
    while j < n:
        ch = text[j]
        if ch == "\\" and j + 1 < n:
            is_ctrl = text[j + 1] == "c" and j + 2 < n
            saw_esc_sq |= text[j + (2 if is_ctrl else 1)] == "'"
            j += 3 if is_ctrl else 2
            continue
        if ch == "'":
            return j + 1, saw_esc_sq
        j += 1
    return n, True


def _has_ps_posix_ansic_squote_hazard(text: str) -> bool:
    """Rileva $'...' contenente \\' o \\c' (divergenza POSIX ANSI-C vs single-quote PS) fuori da quote."""
    if "$'" not in text or ("\\'" not in text and "\\c'" not in text):
        return False
    in_q, i, n = "", 0, len(text)
    while i < n:
        ch = text[i]
        if in_q:
            i, in_q = _step_quoted_haz_char(text, i, n, ch, in_q)
            continue
        if ch == "\\" and i + 1 < n and text[i + 1] in ("\\", "'", '"'):
            i += 2
            continue
        if ch == "$" and i + 1 < n and text[i + 1] == "'":
            i, hit = _scan_ansic_esc_squote(text, i + 2, n)
            if hit:
                return True
            continue
        if ch in ("'", '"'):
            in_q = ch
        i += 1
    return False


def _step_squote_hazard_diverged(text: str, i: int, n: int, ps_in_s: bool, px_in_s: bool) -> Tuple[int, bool, bool, bool]:
    ch = text[i]
    if ch == "'" and i + 1 < n and text[i + 1] == "'" and ps_in_s:
        return i + 2, ps_in_s, px_in_s, False
    if ch == "\\" and i + 1 < n and text[i + 1] in ("\\", "'"):
        if text[i + 1] == "'":
            return i + 2, (not ps_in_s), False, (not ps_in_s or px_in_s)
        return i + 2, ps_in_s, px_in_s, False
    if ch == "'":
        return i + 1, (not ps_in_s), (not px_in_s), False
    return i + 1, ps_in_s, px_in_s, (ch in _SHELL_HAZARD_CHARS)


def _step_squote_hazard(text: str, i: int, n: int, in_d: bool, ps_in_s: bool, px_in_s: bool) -> Tuple[int, bool, bool, bool, bool]:
    ch = text[i]
    if in_d:
        if (ch == "\\" and i + 1 < n and text[i + 1] in ('"', "\\")) or (ch == "`" and i + 1 < n):
            return i + 2, True, ps_in_s, px_in_s, False
        return i + 1, (ch != '"'), ps_in_s, px_in_s, False
    if ps_in_s and px_in_s:
        nxt_i, nxt_s = _step_single_q_dquote(text, i, n)
        return nxt_i, False, nxt_s, nxt_s, False
    if ps_in_s != px_in_s:
        nxt_i, nxt_ps, nxt_px, div = _step_squote_hazard_diverged(text, i, n, ps_in_s, px_in_s)
        return nxt_i, False, nxt_ps, nxt_px, div
    if ch == "\\" and i + 1 < n and text[i + 1] in ("\\", "'"):
        return i + 2, False, (text[i + 1] == "'"), False, False
    if ch == "'":
        return i + 1, False, True, True, False
    if ch == '"':
        return i + 1, True, False, False, False
    return i + 1, False, False, False, False


def _has_ps_posix_squote_hazard(text: str) -> bool:
    """Rileva \\' non quotato dove la lettura POSIX e PowerShell divergono su operatori shell."""
    if "\\'" not in text:
        return False
    in_d, ps_in_s, px_in_s, i, n, diverged = False, False, False, 0, len(text), False
    while i < n:
        i, in_d, ps_in_s, px_in_s, step_div = _step_squote_hazard(text, i, n, in_d, ps_in_s, px_in_s)
        diverged = diverged or step_div
    if ps_in_s != px_in_s:
        return True
    return diverged and any(h in text for h in _QUOTE_HAZARD_TRIGGERS)


def _has_any_ps_posix_quote_hazard(text: str) -> bool:
    return _has_ps_posix_dquote_hazard(text) or _has_ps_posix_ansic_squote_hazard(text) or _has_ps_posix_squote_hazard(text)


def _step_quoted_haz_char(text: str, i: int, n: int, ch: str, in_q: str) -> Tuple[int, str]:
    if in_q == '"' and ((ch == "\\" and i + 1 < n and text[i + 1] in ('"', "\\")) or (ch == "`" and i + 1 < n)):
        return i + 2, in_q
    if in_q == "'" and ch == "'" and i + 1 < n and text[i + 1] == "'":
        return i + 2, in_q
    return i + 1, ("" if ch == in_q else in_q)


def _view_has_unbalanced_quotes(view: str) -> bool:
    """Verifica il bilanciamento quote per ogni segmento di una singola view."""
    if not view or not view.strip():
        return False
    from _internal.nk_hook_gate.shell_tokenize import _split_shell_segments, _tokenize_shell_tokens

    segs = _split_shell_segments(view)
    if not segs or any(seg.strip() and _tokenize_shell_tokens(seg) is None for seg in segs):
        return True
    return _has_any_ps_posix_quote_hazard(view)


def _any_ctx_unbalanced_quotes(
    primary_views: Tuple[str, ...], all_views: Tuple[str, ...], all_segments: Tuple[str, ...], tok_fn: Any,
) -> bool:
    if any(_view_has_unbalanced_quotes(v) for v in primary_views):
        return True
    return any(_has_any_ps_posix_quote_hazard(v) for v in all_views) or any(tok_fn(seg) is None for seg in all_segments)


@dataclass(frozen=True, slots=True)
class CommandContext:
    """Vista immutabile multi-stadio (raw, deobf, unwrapped, segments) di un comando shell."""

    raw: str
    deobf: str
    unwrapped: Tuple[str, ...]
    all_views: Tuple[str, ...]
    top_segments: Tuple[str, ...]
    all_segments: Tuple[str, ...]
    any_unbalanced_quotes: bool
    unwrap_depth_exceeded: bool


def _is_balanced_synthetic_view(view: str, split_fn: Any, tok_fn: Any) -> bool:
    segs = split_fn(view)
    return bool(segs) and all(tok_fn(s) is not None for s in segs if s.strip())


def _collect_ps_comment_views(raw: str) -> List[str]:
    if "#" not in raw:
        return []
    from _internal.nk_hook_gate.shell_tokenize import _deobfuscate_ps_backticks, _split_shell_segments, _strip_ps_comments_pass, _tokenize_shell_tokens
    extra: List[str] = []
    for agg in (False, True):
        stripped = _strip_ps_comments_pass(raw, agg)
        if stripped == raw or not _is_balanced_synthetic_view(stripped, _split_shell_segments, _tokenize_shell_tokens):
            continue
        for cand in (stripped, _deobfuscate_ps_backticks(stripped)):
            if cand and cand not in extra:
                extra.append(cand)
    return extra


def _collect_views_and_segments(raw: str, deobf: str, unwrapped: Tuple[str, ...]) -> Tuple[Tuple[str, ...], Tuple[str, ...], Tuple[str, ...]]:
    """Costruisce tuple deduplicate di viste e segmenti shell per CommandContext."""
    from _internal.nk_hook_gate.shell_tokenize import _split_shell_segments
    views_list: List[str] = [raw]
    for cand in (deobf, *unwrapped, *_collect_ps_comment_views(raw)):
        if cand not in views_list:
            views_list.append(cand)
    all_views = tuple(views_list)
    top_segs = tuple(s for s in (_split_shell_segments(deobf) or ([deobf] if deobf.strip() else [])) if s.strip())
    all_segs_list: List[str] = []
    seen_segs: set[str] = set()
    for view in all_views:
        for seg in _split_shell_segments(view) or ([view] if view.strip() else []):
            if seg.strip() and seg not in seen_segs:
                seen_segs.add(seg)
                all_segs_list.append(seg)
    return all_views, top_segs, tuple(all_segs_list)


def build_command_context(raw_cmd: str, max_depth: int = 4) -> CommandContext:
    """Costruisce CommandContext dopo eventuale promozione target->cmd tracciando quote e depth."""
    from _internal.nk_hook_gate.shell_tokenize import _deobfuscate_ps_backticks, _tokenize_shell_tokens, _unwrap_shell_subcommands_ex
    raw = str(raw_cmd or "")
    deobf = _deobfuscate_ps_backticks(raw)
    unwrapped_list, depth_exceeded = _unwrap_shell_subcommands_ex(raw, max_depth=max_depth)
    unwrapped = tuple(unwrapped_list)
    all_views, top_segs, all_segments = _collect_views_and_segments(raw, deobf, unwrapped)
    primary_views = (raw, deobf, *unwrapped)
    any_unbal = _any_ctx_unbalanced_quotes(primary_views, all_views, all_segments, _tokenize_shell_tokens)
    return CommandContext(raw=raw, deobf=deobf, unwrapped=unwrapped, all_views=all_views, top_segments=top_segs, all_segments=all_segments, any_unbalanced_quotes=any_unbal, unwrap_depth_exceeded=depth_exceeded)


_TEMP_ENV_RE = re.compile(r"%(TEMP|TMP|LOCALAPPDATA)%|\$\{env:(TEMP|TMP|LOCALAPPDATA)\}|\$env:(TEMP|TMP|LOCALAPPDATA)\b", re.IGNORECASE)


def expand_temp_env_vars(raw_path: str) -> str:
    """Espande %TEMP%, %TMP%, $env:TEMP, $env:TMP e %LOCALAPPDATA% prima di risolvere il path."""
    if not raw_path or ("%" not in raw_path and "$env:" not in raw_path.lower() and "${env:" not in raw_path.lower()):
        return raw_path
    temp_val = os.environ.get("TEMP", "").strip() or tempfile.gettempdir()
    tmp_val = os.environ.get("TMP", "").strip() or temp_val
    local_val = os.environ.get("LOCALAPPDATA", "").strip()
    if not local_val and temp_val.replace("\\", "/").rstrip("/").lower().endswith("/appdata/local/temp"):
        local_val = str(Path(temp_val).parent.parent)
    mapping = {"temp": temp_val, "tmp": tmp_val, "localappdata": local_val}

    def _repl(match: re.Match[str]) -> str:
        val = mapping.get((match.group(1) or match.group(2) or match.group(3) or "").lower(), "")
        return val or match.group(0)

    return _TEMP_ENV_RE.sub(_repl, raw_path)


_RO_GEMINI_ALLOWED_EXTS = frozenset((".json", ".md", ".txt"))
_TEAMWORK_RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_BUILTIN_SKILL_FILE_RE = re.compile(r"^(?:(?:[a-z]:)?(?:/[^/\n\r;|&]+)*|~|%userprofile%|%home%|\$home)/\.gemini/antigravity/builtin/skills/[a-z0-9_.-]+/[^\s;|&\"']+$", re.IGNORECASE)
_MCP_SCHEMA_FILE_RE = re.compile(r"^(?:(?:[a-z]:)?(?:/[^/\n\r;|&]+)*|~|%userprofile%|%home%|\$home)/\.gemini/antigravity/mcp/[a-z0-9_.-]+/[^\s;|&\"']+\.(?:json|md)$", re.IGNORECASE)
_PLUGIN_SKILL_FILE_RE = re.compile(r"^(?:(?:[a-z]:)?(?:/[^/\n\r;|&]+)*|~|%userprofile%|%home%|\$home)/\.gemini/config/plugins/[a-z0-9_.-]+/skills/(?:[a-z0-9_.-]+/)*[^\s;|&\"']+\.(?:md|json|txt)$", re.IGNORECASE)


def is_safe_teamwork_run_id(run_id: str) -> bool:
    """Verifica che run_id rispetti ^[A-Za-z0-9._-]{1,128}$ senza '.' o '..'."""
    return bool(run_id and run_id not in (".", "..") and ".." not in run_id and _TEAMWORK_RUN_ID_RE.fullmatch(run_id))


def _extract_raw_teamwork_run_id(cand_c: Path) -> str:
    parts = cand_c.parts
    for idx, part in enumerate(parts):
        if part.lower().rstrip(". ") == ".gemini":
            return parts[idx + 4] if idx + 4 < len(parts) else ""
    return ""


def _is_teamwork_subpath_allowed(sub_parts: List[str], under_home: bool, cand_c: Path) -> bool:
    """Consente accesso RO/write sotto ~/.gemini/antigravity/scratch/teamwork/<safe_run_id>/."""
    if not under_home or len(sub_parts) < 4 or any(p == ".." for p in sub_parts) or any(p == ".." for p in cand_c.parts):
        return False
    return is_safe_teamwork_run_id(_extract_raw_teamwork_run_id(cand_c) or sub_parts[3])


def is_ro_gemini_allowlisted_str(norm: str) -> bool:
    """True se il path normalizzato punta esattamente a un file skill/mcp/plugin consentito in RO."""
    if norm.lower().count(".gemini") != 1 or ".." in norm.split("/"):
        return False
    stripped = norm.strip()
    return bool(_BUILTIN_SKILL_FILE_RE.fullmatch(stripped) or _MCP_SCHEMA_FILE_RE.fullmatch(stripped) or _PLUGIN_SKILL_FILE_RE.fullmatch(stripped))


def _is_brain_subpath_allowed(sub_parts: List[str], under_home: bool, conv_id: Optional[str]) -> bool:
    """Consente lettura RO di ~/.gemini/antigravity/brain/<cid>[/<file>] (incluso cross-conversation)."""
    if not under_home or len(sub_parts) < 3 or not sub_parts[2]:
        return False
    return not (conv_id is not None and (not conv_id or conv_id.startswith("default_")))


def _is_builtin_or_mcp_ro(sub_parts: List[str], cand_c: Path) -> bool:
    if sub_parts[:3] == ["antigravity", "builtin", "skills"]:
        return len(sub_parts) >= 5 and bool(sub_parts[3] and sub_parts[4])
    if sub_parts[:2] == ["antigravity", "mcp"]:
        return len(sub_parts) >= 4 and bool(sub_parts[2] and sub_parts[3]) and cand_c.suffix.lower() in (".json", ".md")
    return False


def _is_plugin_skill_ro(sub_parts: List[str], cand_c: Path) -> bool:
    is_plug = sub_parts[:2] == ["config", "plugins"] and len(sub_parts) >= 5 and sub_parts[3] == "skills"
    return bool(is_plug and sub_parts[2] and all(sub_parts[4:]) and cand_c.suffix.lower() in _RO_GEMINI_ALLOWED_EXTS)


def _is_ro_skill_or_mcp_cand(sub_parts: List[str], under_home: bool, cand_c: Path) -> bool:
    return bool(under_home and not cand_c.is_dir() and (_is_builtin_or_mcp_ro(sub_parts, cand_c) or _is_plugin_skill_ro(sub_parts, cand_c)))


def is_allowed_gemini_ro_cand(sub_parts: List[str], under_home: bool, conv_id: Optional[str], allow_ro_gemini: bool, cand_c: Path) -> bool:
    """Consente lettura RO strict sotto ~/.gemini per brain/, scratch/teamwork/, builtin/skills/, mcp/ e config/plugins/*/skills/."""
    if sub_parts[:2] == ["antigravity", "brain"]:
        return _is_brain_subpath_allowed(sub_parts, under_home, conv_id)
    if sub_parts[:3] == ["antigravity", "scratch", "teamwork"]:
        return _is_teamwork_subpath_allowed(sub_parts, under_home, cand_c)
    return bool(allow_ro_gemini) and _is_ro_skill_or_mcp_cand(sub_parts, under_home, cand_c)


def _temp_runtime_roots() -> tuple[Path, ...]:
    cands = [v.strip() for k in ("TEMP", "TMP", "TMPDIR") if (v := os.environ.get(k, "").strip())] or [tempfile.gettempdir()]
    return tuple(Path(os.path.realpath(os.path.expanduser(c))) for c in cands)


def _has_env_runtime_match(cand_c: Path) -> bool:
    for env_key in ("NK_HOOKS_TEMP_DIR", "NK_PARALLEL_DIR", "NK_MISSION_HUB_DIR"):
        if env_val := os.environ.get(env_key, "").strip():
            canon = Path(os.path.realpath(os.path.expanduser(env_val)))
            if cand_c == canon or canon in cand_c.parents:
                return True
    return False


def _has_exempt_before_hub(parts: tuple[str, ...]) -> bool:
    lows = [p.lower().rstrip(". ") for p in parts]
    if "nk_mission_hub" not in lows:
        return False
    return bool(set(lows[: lows.index("nk_mission_hub")]) & {".staging", "scripts", "_internal"})


def is_protected_temp_runtime_dir(cand_c: Path, raw_parts: tuple[str, ...]) -> bool:
    """True per directory di stato/registry runtime protette in %TEMP% (nk_hooks, nk_parallel, nk_mission_hub)."""
    cand_r = Path(os.path.realpath(os.path.expanduser(str(cand_c))))
    if _has_env_runtime_match(cand_r):
        return True
    norm_parts = {p.lower().rstrip(". ") for p in (*raw_parts, *cand_c.parts, *cand_r.parts)}
    if norm_parts & {"nk_hooks", "nk_parallel"}:
        return True
    if "nk_mission_hub" in norm_parts and not (_has_exempt_before_hub(raw_parts) and _has_exempt_before_hub(cand_c.parts) and _has_exempt_before_hub(cand_r.parts)):
        return any(cand_r == r or r in cand_r.parents for r in _temp_runtime_roots())
    return False


_EXPORT_GROUPS: Dict[str, Tuple[str, ...]] = {
    "_internal.nk_common": ("init_nk_facade",),
    "_internal.nk_hook_gate": ("CommandContext", "build_command_context", "_IS_WIN", "_HUB_ROOT", "_is_safe_conv_id", "_READ_ONLY_TOOLS_SET"),
    "_internal.nk_hook_gate.shell_redaction": ("build_ast_symtab",),
    "_internal.nk_hook_gate.cli_dispatch": ("dispatch_hook_cli",),
    "_internal.nk_hook_gate.constants": (
        "HALLUCINATED_SCRIPT_DENYLIST", "_AUTH_PY_TOK_RE", "_AUTH_SCRIPT_RE", "_AUTH_SCRIPT_TOK_RE", "_CERT_RE",
        "_CHAINED_FILE_WRITE_RE", "_CMD_C_WRAPPER_RE", "_CMD_WORD_WRITE_RE", "_CMD_WRITE_INDICATORS", "_DELEGATION_TOOLS",
        "_DESTRUCTIVE_GIT_RE", "_DYNAMIC_PS_EXEC_RE", "_ENCODED_CMD_RE", "_FENCED_CODE_BLOCK_RE", "_FS_PATH_PREFIX_RE",
        "_MCP_CHROME_DEVTOOLS_TOOLS", "_MCP_MUTATING_TOOL_RE", "_MCP_PATH_KEY_SUBSTRINGS",
        "_OPEN_TOKEN_RE", "_PATH_CTOR_TOKEN_RE", "_PATH_MUTATION_METHOD_RE", "_PROD_DIR_PREFIXES", "_PROMPT_FLAG_SCAN_RE",
        "_PROMPT_SHELL_HAZARD_RE", "_PROTECTED_DIR_CMD_RE", "_PROTECTED_PROJECT_SEGMENTS", "_PS_CALL_WRITE_RE",
        "_PS_COMMAND_WRAPPER_RE", "_PY_EXE_TOK_RE", "_READONLY_OPEN_TAIL_RE", "_READ_ONLY_TOOLS", "_REPARSE_ATTR_MASK",
        "_RETRY_WINERRORS", "_SAFE_CONV_ID_RE", "_SAFE_DIR_COMPONENTS", "_SAFE_ROOT_FILENAMES", "_SAFE_SI_CMD_START_RE",
        "_SAFE_SI_FORBIDDEN_RE", "_SAFE_SI_QUOTED_ARG_RE", "_SCRIPTS_PY_TOK_RE", "_SHELL_CMD_START_RE", "_STOP_SPOOF_ROLES",
        "_STOP_SPOOF_SOURCES", "_STOP_SPOOF_TYPES", "_UNSTAGE_CODE_DIR_CMD_RE", "_WORKSPACE_ROOT", "_strip_markdown_code_spans",
        "_strip_wrapping_quotes", "pre_command_gate", "_ARCHIVE_EXTRACT_RE", "_DYN_IMPORT_REFLECT_RE",
    ),
    "_internal.nk_hook_gate.json_io": ("_extract_first_section", "_extract_historical_headers", "_get_hooks_temp_dir", "_is_path_reparse_point", "_log_shadow_decision", "_read_json_safe", "_read_stdin_payload_ex", "_resolve_conv_id", "_sha256_file", "_write_json_atomic_safe"),
    "_internal.nk_hook_gate.path_safety": ("_canonical_path", "_has_ancestor_reparse_escape", "_has_ntfs_ads_stream", "_is_safe_redirection_target", "_is_valid_staging_path", "_is_whitelisted_outside_staging", "_resolve_effective_hub_root", "_resolve_target_path", "_sanitize_staged_tokens_in_cmd"),
    "_internal.nk_hook_gate.shell_parser": ("_deobfuscate_ps_backticks", "_extract_balanced_parens", "_extract_redirection_targets", "_extract_redirection_targets_single", "_has_unquoted_ps_backtick_obfuscation", "_split_top_level_args", "_unwrap_shell_subcommands", "_extract_output_flag_targets", "_extract_archive_targets"),
    "_internal.nk_hook_gate.shell_write_detector": ("_has_balanced_path_mutation", "_has_cmd_write_indicator", "_has_non_readonly_open", "_has_non_redirection_write_indicator", "_is_authorized_script_invocation", "_mask_balanced_prompt_payloads", "_redact_safe_si_literals", "_scan_quotes_clean", "_strip_readonly_search_patterns"),
    "_internal.nk_hook_gate.target_classifier": ("_classify_protected_target", "_classify_redirection_target_violation", "_classify_non_redirection_write_targets"),
    "_internal.nk_hook_gate.write_gate": ("_handle_write_gate", "evaluate_pre_tool_use"),
    "_internal.nk_hook_gate.ast_inline_guard": ("extract_python_inline_c_payloads", "inspect_python_source_mutations", "inspect_script_file_ast"),
}
_LAZY_EXPORT_MAP: Dict[str, str] = {sym: mod for mod, syms in _EXPORT_GROUPS.items() for sym in syms}


def resolve_lazy_export(name: str) -> Optional[str]:
    """Restituisce il nome del modulo per un simbolo esportato o None."""
    return _LAZY_EXPORT_MAP.get(name) if name else None


def get_lazy_export_map() -> Dict[str, str]:
    """Restituisce una copia della mappa di export lazy di nk_hook_gate."""
    return dict(_LAZY_EXPORT_MAP)


_PY_VERBS = frozenset(("python", "python3", "py", "pythonw", "pyw", "python3w"))
_PY_ARG_FLAGS = frozenset(("-w", "-x", "--check-hash-based-pycs"))
_PY_C_FLAG_RE = re.compile(r"^-[bdeiopqrsuvx]*c(.*)$", re.IGNORECASE)


def _norm_py_verb(tok: str) -> str:
    """Normalizza il nome dell'eseguibile Python rimuovendo &, parentesi, percorso e .exe."""
    s = _strip_quotes(str(tok or ""))
    base = os.path.basename(s.lstrip("&({$@").rstrip(")}").strip("\"'").replace("\\", "/")).lower()
    return base[:-4] if base.endswith(".exe") else base


def _consume_py_c_flag(words: List[str], idx: int, payloads: List[str], skip_indices: Set[int]) -> bool:
    """Riconosce flag inline Python -c o combinati (-Bc, -Pc, -Rc, -c'code') estraendo il codice."""
    if not (m := _PY_C_FLAG_RE.match(words[idx])):
        return False
    skip_indices.add(idx)
    if inline_tail := m.group(1):
        payloads.append(inline_tail)
    elif idx + 1 < len(words):
        payloads.append(words[idx + 1])
        skip_indices.add(idx + 1)
    return True


_PY_VER_VERB_RE = re.compile(r"^python(?:w)?[23](?:\.\d+t?)?w?$")
_ENV_VAL_LONG_FLAGS = ("--unset", "--chdir", "--argv0", "--split-string")
_ENV_VAL_SHORT_CHARS = frozenset(("u", "c", "a", "s"))
_ENV_KV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=", re.DOTALL)


def _is_env_assign_tok(tok: str) -> bool:
    return bool(_ENV_KV_RE.match(tok.lstrip("&({$@")))


def _is_shell_meta_tok(tok: str) -> bool:
    return bool(tok) and all(ch in "&({$@" for ch in tok)


def _norm_wrap_verb(tok: str) -> str:
    v = _norm_py_verb(tok)
    return v[:-4] if v.endswith((".cmd", ".bat")) else v


def _is_py_inline_verb(tok: str) -> bool:
    v = _norm_wrap_verb(tok)
    return v in _PY_VERBS or bool(_PY_VER_VERB_RE.match(v))


def _env_flag_takes_value(wl: str) -> bool:
    if wl.startswith("--"):
        return len(wl) >= 3 and "=" not in wl and any(f.startswith(wl) for f in _ENV_VAL_LONG_FLAGS)
    if wl.startswith("-") and len(wl) >= 2:
        for pos, ch in enumerate(wl[1:], 1):
            if ch in _ENV_VAL_SHORT_CHARS:
                return pos == len(wl) - 1
    return False


def _skip_inline_env_flags(words: List[str], idx: int) -> int:
    n = len(words)
    while idx < n:
        wl = words[idx].lower()
        if wl == "--":
            return idx + 1
        if _env_flag_takes_value(wl):
            idx += 2
        elif wl.startswith("-") or _is_env_assign_tok(words[idx]):
            idx += 1
        else:
            return idx
    return idx


def _advance_inline_py_idx(words: List[str]) -> int:
    idx, n = 0, len(words)
    while idx < n:
        w = words[idx]
        if _norm_wrap_verb(w) == "env":
            idx = _skip_inline_env_flags(words, idx + 1)
        elif _is_shell_meta_tok(w) or _is_env_assign_tok(w):
            idx += 1
        else:
            break
    return idx


def extract_python_inline_c_payloads(tokens: Sequence[Tuple[str, str, bool]]) -> Tuple[List[str], Set[int]]:
    """Isola gli argomenti inline di python/python3.x/py -c/-Bc/-Pc anche dietro wrapper env/VAR=val."""
    if not tokens:
        return [], set()
    words = [u for _, u, _ in tokens]
    first_idx = _advance_inline_py_idx(words)
    if first_idx >= len(words) or not _is_py_inline_verb(words[first_idx]):
        return [], set()
    payloads, skip_indices, i, n = [], set(), first_idx + 1, len(words)
    while i < n:
        wl = words[i].lower()
        if _consume_py_c_flag(words, i, payloads, skip_indices):
            break
        if wl in _PY_ARG_FLAGS:
            i += 2
            continue
        if not wl.startswith("-"):
            break
        i += 1
    return payloads, skip_indices


_ENV_EXPAND_RE = re.compile(r"%(USERPROFILE|LOCALAPPDATA|TEMP|TMP|WINDIR|SYSTEMROOT|PROGRAMFILES(?:\(X86\))?)%|\$\{?env:(USERPROFILE|LOCALAPPDATA|TEMP|TMP|WINDIR|SYSTEMROOT|PROGRAMFILES(?:\(X86\))?)\}?|\$HOME\b", re.IGNORECASE)


def _strip_quotes(raw_s: str) -> str:
    s = raw_s.strip()
    return s[1:-1].strip() if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"') else s


def _lookup_home_or_la(key: str) -> str:
    if key == "LOCALAPPDATA":
        return os.environ.get("LOCALAPPDATA") or str(Path(os.path.expanduser("~")) / "AppData" / "Local")
    return os.environ.get("USERPROFILE") or os.environ.get("HOME") or os.path.expanduser("~")


def _lookup_env_placeholder(key: str) -> str:
    if key in ("USERPROFILE", "HOME", "LOCALAPPDATA"):
        return _lookup_home_or_la(key)
    if key in ("WINDIR", "SYSTEMROOT"):
        return os.environ.get(key) or os.environ.get("SystemRoot") or r"C:\Windows"
    if key.startswith("PROGRAMFILES"):
        return os.environ.get(key) or (r"C:\Program Files (x86)" if "X86" in key else r"C:\Program Files")
    return os.environ.get(key) or tempfile.gettempdir()


def _expand_sensitive_path(raw_s: str) -> str:
    """Espande ~, %USERPROFILE%, %LOCALAPPDATA%, %WINDIR%, %PROGRAMFILES% e %TEMP%/%TMP%."""
    cleaned = _strip_quotes(raw_s)
    if cleaned == "~" or cleaned.startswith(("~/", "~\\")):
        cleaned = _lookup_home_or_la("HOME") + cleaned[1:]
    return _ENV_EXPAND_RE.sub(lambda m: _lookup_env_placeholder((m.group(1) or m.group(2) or "HOME").upper()), cleaned)
