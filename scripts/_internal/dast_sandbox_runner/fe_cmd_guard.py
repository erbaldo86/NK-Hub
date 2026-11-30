# -*- coding: utf-8 -*-
"""Guardia statica comandi shell/node/pkg-manager contro mutazioni su node_modules."""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Sequence, Tuple, Union

_MUTATING_PKG_ACTIONS: Dict[str, Tuple[str, ...]] = {
    "npm": (
        "install", "i", "ci", "update", "up", "un", "uninstall",
        "remove", "rm", "unlink", "prune", "add", "link", "rebuild", "dedupe", "ddp",
    ),
    "yarn": ("install", "add", "remove", "unlink", "upgrade", "up", "link"),
    "pnpm": ("install", "i", "add", "remove", "rm", "unlink", "prune", "update", "up", "link"),
    "bun": ("install", "i", "add", "remove", "rm", "update", "link"),
}
_PKG_WRAPPERS = frozenset(("npx", "pnpx", "bunx", "corepack"))
_WRAPPER_VALUE_FLAGS = frozenset((
    "-p", "--package", "--shell", "--prefix", "--cwd", "--dir", "--config",
    "--registry", "--cache", "--workspace", "-w", "--userconfig", "--globalconfig", "--filter",
))
_WRAPPER_EXEC_FLAGS = frozenset(("-c", "--call"))
_SHELL_WRAPPERS = frozenset(("cmd", "powershell", "pwsh", "sh", "bash"))
_PKG_VALUE_FLAGS = frozenset((
    "--prefix", "-c", "--cwd", "--dir", "--config", "--registry",
    "--cache", "--workspace", "-w", "--userconfig", "--globalconfig", "--filter",
))
_SAFE_SCRIPT_VERBS = frozenset(("run", "run-script", "test", "t", "exec", "x"))
_FS_MUTATION_VERBS = frozenset((
    "rm", "rmdir", "rd", "del", "erase", "unlink", "mv", "move",
    "ren", "rename", "remove-item", "move-item", "rename-item",
))
_SHELL_SPLIT_RE = re.compile(r"(?:&&|\|\||[;|&])")
_SHELL_NODE_MUTATION_RE = re.compile(
    r"\b(?:rm|rmdir|rd|del|erase|unlink|remove-item|move-item|rename-item|new-item|"
    r"set-content|out-file|chmod|chown|truncate|rmsync|rmdirsync|unlinksync|writefilesync|mkdirsync)\b",
    re.IGNORECASE,
)
_NODE_EVAL_FLAGS = frozenset(("-e", "--eval", "-p", "--print"))
_NODE_MUTATING_CODE_RE = re.compile(
    r"\b(?:rm|rmdir|unlink|write|writefile|mkdir|rename|copy|copyfile|cp|"
    r"chmod|chown|truncate|append|appendfile|createwritestream|"
    r"exec|execfile|spawn|install|uninstall|remove|prune)(?:sync)?\b",
    re.IGNORECASE,
)
_INLINE_PKG_MUT_RE = re.compile(
    r"\b(?:npm\s+(?:install|i|ci|update|up|un|uninstall|remove|rm|unlink|prune|add|link|rebuild|dedupe|ddp|audit\s+fix)"
    r"|(?:yarn|pnpm|bun)\s+(?:install|i|add|remove|rm|unlink|prune|update|up|upgrade|link))\b",
    re.IGNORECASE,
)


def _split_shell_quote_aware(seg: str) -> List[str]:
    tokens: List[str] = []
    buf: List[str] = []
    quote: Optional[str] = None
    i, n = 0, len(seg)
    while i < n:
        ch = seg[i]
        if quote is not None:
            if ch == "\\" and i + 1 < n and seg[i + 1] == quote:
                buf.extend((ch, seg[i + 1]))
                i += 2
                continue
            if ch == quote:
                quote = None
            buf.append(ch)
        elif ch in ('"', "'"):
            quote = ch
            buf.append(ch)
        elif ch.isspace():
            if buf:
                tokens.append("".join(buf))
                buf.clear()
        else:
            buf.append(ch)
        i += 1
    if buf:
        tokens.append("".join(buf))
    return [tok.strip("\"'") for tok in tokens if tok.strip("\"'")]


def _split_cmd_tokens(seg: Union[str, Sequence[str]]) -> List[str]:
    if isinstance(seg, str):
        return _split_shell_quote_aware(seg)
    return [str(tok).strip("\"'") for tok in seg if str(tok).strip("\"'")]


def _norm_bin_name(tok: str) -> str:
    base = tok.replace("\\", "/").rsplit("/", 1)[-1].lower()
    for ext in (".exe", ".cmd", ".bat"):
        if base.endswith(ext):
            base = base[: -len(ext)]
    return base


def _collect_pkg_positionals(rest: Sequence[str]) -> List[str]:
    positionals: List[str] = []
    skip_next = False
    for raw in rest:
        if skip_next:
            skip_next = False
            continue
        low = raw.lower()
        if low == "--":
            break
        if low.startswith("-"):
            if "=" not in low and low in _PKG_VALUE_FLAGS:
                skip_next = True
            continue
        positionals.append(low)
    return positionals


def _skip_pkg_wrappers(toks: Sequence[str]) -> int:
    idx = 0
    while idx < len(toks) and _norm_bin_name(toks[idx]) in _PKG_WRAPPERS:
        idx += 1
        while idx < len(toks) and toks[idx].startswith("-"):
            raw_tok = toks[idx]
            flag = raw_tok.lower()
            if flag == "--":
                idx += 1
                break
            if "=" in flag:
                flag_name, eq_val = raw_tok.split("=", 1)
                if flag_name.lower() in _WRAPPER_EXEC_FLAGS:
                    assert_no_node_modules_mutation_cmd(eq_val.strip("\"'"))
                idx += 1
                continue
            if flag in _WRAPPER_EXEC_FLAGS:
                if idx + 1 < len(toks):
                    assert_no_node_modules_mutation_cmd(toks[idx + 1].strip("\"'"))
                idx += 2
                continue
            if flag in _WRAPPER_VALUE_FLAGS:
                idx += 2
                continue
            idx += 1
    return idx


def _assert_shell_payload_safe(rest: Sequence[str], raw_str: str) -> None:
    joined_low = " ".join(rest).lower()
    if any(t.lower() in ("-enc", "-encodedcommand", "-ec") for t in rest):
        raise ValueError(f"NODE_MODULES_MUTATION_FORBIDDEN: shell encoded command ({raw_str})")
    if "node_modules" in joined_low and (_SHELL_NODE_MUTATION_RE.search(joined_low) or ">" in joined_low):
        raise ValueError(f"NODE_MODULES_MUTATION_FORBIDDEN: shell node_modules mutation ({raw_str})")


def _check_shell_wrapper(rest: Sequence[str], raw_str: str) -> None:
    _assert_shell_payload_safe(rest, raw_str)
    non_flags = [a for a in rest if not a.startswith(("-", "/"))]
    if len(non_flags) > 1:
        assert_no_node_modules_mutation_cmd(" ".join(non_flags))
    for arg in non_flags:
        assert_no_node_modules_mutation_cmd(arg)


def _check_node_inline_cmd(rest: Sequence[str], raw_str: str) -> None:
    inline_chunks: List[str] = []
    for i, tok in enumerate(rest):
        low = tok.lower()
        if low in _NODE_EVAL_FLAGS and i + 1 < len(rest):
            inline_chunks.append(rest[i + 1])
        elif low.startswith(("-e=", "-p=", "--eval=", "--print=")):
            inline_chunks.append(tok.split("=", 1)[1].strip("\"'"))
    if not inline_chunks:
        return
    joined = " ".join(inline_chunks)
    if "node_modules" in joined.lower() and _NODE_MUTATING_CODE_RE.search(joined):
        raise ValueError(f"NODE_MODULES_MUTATION_FORBIDDEN: node inline mutation ({raw_str})")
    if _INLINE_PKG_MUT_RE.search(joined):
        raise ValueError(f"NODE_MODULES_MUTATION_FORBIDDEN: node inline pkg mutation ({raw_str})")
    assert_no_node_modules_mutation_cmd(joined)


def _check_exec_tail(pos: Sequence[str], tail: Sequence[str], raw_str: str) -> None:
    if not pos or pos[0] not in ("exec", "x"):
        return
    after = tail[tail.index("--") + 1 :] if "--" in tail else list(pos[1:])
    _check_segment_node_mutation(after, raw_str)


def _check_pkg_manager_mutation(verb: str, tail: Sequence[str], raw_str: str) -> None:
    pos = _collect_pkg_positionals(tail)
    if verb == "yarn" and not pos:
        raise ValueError(f"NODE_MODULES_MUTATION_FORBIDDEN: bare yarn install ({raw_str})")
    if verb == "npm" and len(pos) >= 2 and pos[0] == "audit" and "fix" in pos[1:]:
        raise ValueError(f"NODE_MODULES_MUTATION_FORBIDDEN: npm audit fix ({raw_str})")
    if pos and pos[0] not in _SAFE_SCRIPT_VERBS:
        bad = next((a for a in pos if a in _MUTATING_PKG_ACTIONS[verb]), None)
        if bad is not None:
            raise ValueError(f"NODE_MODULES_MUTATION_FORBIDDEN: {verb} {bad} ({raw_str})")
    _check_exec_tail(pos, tail, raw_str)


def _check_segment_node_mutation(seg: Union[str, Sequence[str]], raw_str: str) -> None:
    toks = _split_cmd_tokens(seg)
    if not toks:
        return
    idx = _skip_pkg_wrappers(toks)
    if idx >= len(toks):
        return
    verb = _norm_bin_name(toks[idx])
    tail = toks[idx + 1 :]
    if verb in _SHELL_WRAPPERS:
        _check_shell_wrapper(tail, raw_str)
        return
    if verb == "node":
        _check_node_inline_cmd(tail, raw_str)
        return
    if verb in _FS_MUTATION_VERBS and "node_modules" in " ".join(tail).lower():
        raise ValueError(f"NODE_MODULES_MUTATION_FORBIDDEN: {verb} node_modules ({raw_str})")
    if verb in _MUTATING_PKG_ACTIONS:
        _check_pkg_manager_mutation(verb, tail, raw_str)


def assert_no_node_modules_mutation_cmd(cmd: Union[str, Sequence[str]]) -> None:
    """Vieta comandi npm/yarn/pnpm/bun/shell/node che mutano node_modules condivisi."""
    raw_str = cmd if isinstance(cmd, str) else " ".join(str(x) for x in cmd)
    segments = _SHELL_SPLIT_RE.split(cmd) if isinstance(cmd, str) else [cmd]
    for seg in segments:
        _check_segment_node_mutation(seg, raw_str)
