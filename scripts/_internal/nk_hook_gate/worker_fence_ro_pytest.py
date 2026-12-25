# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib fail-closed pytest flag and testpaths validator for worker-fence RO allowlist.
"""Fail-closed pytest flag & discovery allowlist for worker-fence/v1 (pure stdlib, -I -S safe)."""

from __future__ import annotations

import configparser
import os
import re
from pathlib import Path
from typing import Callable, Dict, FrozenSet, Optional, Sequence, Tuple

from _internal.nk_hook_gate.worker_fence_ro_primitives import (
    DIGITS_RE as _DIGITS_RE,
    has_backslash_flag_escape as _has_backslash_flag_escape,
    has_bad_path_syntax as _has_bad_path_syntax,
    has_ctrl_char as _has_ctrl_char,
    has_existing_reparse_chain as _has_existing_reparse_chain,
    has_unc_arg_value as _has_unc_arg_value,
    has_unpromoted_segment as _has_unpromoted_segment,
    is_cabina_workspace as _is_cabina_workspace,
    is_cabina_writable_target as _is_cabina_writable_target,
    is_existing_non_ext_file as _is_existing_non_ext_file,
    is_safe_non_root_exec_path as _is_safe_non_root_exec_path,
    strip_dot_slash as _strip_dot_slash,
)

_BAD_RAW_PYTEST_CHARS: FrozenSet[str] = frozenset("\"',")
_PYTEST_NO_PLUGIN_RE = re.compile(r"^no:[A-Za-z0-9_]{1,48}\Z")
_CABINA_WRITABLE_DIRS: FrozenSet[str] = frozenset(("state", "lab", "triage"))

_BAD_PYTEST_EXACT: FrozenSet[str] = frozenset(
    (
        "-o",
        "--override-ini",
        "-c",
        "--config-file",
        "-p",
        "--rootdir",
        "--basetemp",
        "--junitxml",
        "--junit-xml",
        "--cov",
        "--cov-config",
        "--cov-report",
        "--cov-append",
        "--log-file",
        "--cache-clear",
        "--confcutdir",
        "--import-mode",
        "--resultlog",
        "--result-log",
        "--html",
        "--self-contained-html",
        "--json-report",
        "--json-report-file",
        "--capture-file",
        "--profile",
        "--profile-svg",
        "--pastebin",
        "--pre",
        "--toolexec",
        "--python-executable",
    )
)
_BAD_PYTEST_PREFIXES: Tuple[str, ...] = tuple(
    f"{f}=" for f in _BAD_PYTEST_EXACT if f.startswith("--")
) + ("-o=", "-c=", "-p=", "--cov-", "--junit", "--json-report", "--log-file-")

_PYTEST_SAFE_BOOL_FLAGS: FrozenSet[str] = frozenset(
    (
        "-q",
        "--quiet",
        "-v",
        "--verbose",
        "-s",
        "-x",
        "--exitfirst",
        "-l",
        "--showlocals",
        "--collect-only",
        "--co",
        "--no-header",
        "--no-summary",
        "--strict-markers",
        "--strict-config",
        "--disable-warnings",
        "--full-trace",
        "--version",
        "-V",
        "--help",
        "-h",
    )
)
_PYTEST_SAFE_SHORT_CHARS: FrozenSet[str] = frozenset(("q", "v", "s", "x", "l"))
_PYTEST_SAFE_R_SHORT_RE = re.compile(r"^-r[aAfEsxXpPnN]{1,8}\Z")
_PYTEST_SAFE_EXPR_RE = re.compile(r"^[A-Za-z0-9_ .:\-\[\]/()+]+\Z")
_PYTEST_SAFE_WORKERS_RE = re.compile(r"^(?:auto|\d{1,3})\Z")
_PYTEST_SAFE_VAL_FLAGS: FrozenSet[str] = frozenset(
    (
        "-k",
        "-m",
        "-r",
        "-n",
        "--tb",
        "--maxfail",
        "--durations",
        "--color",
        "--capture",
        "--show-capture",
        "--timeout",
    )
)
_PYTEST_ALT_CONFIG_NAMES: FrozenSet[str] = frozenset(
    (
        "pyproject.toml",
        "setup.cfg",
        "tox.ini",
        "pytest.ini",
        ".pytest.ini",
        "pytest.toml",
        ".pytest.toml",
    )
)
_PYTEST_SHADOW_CONFIG_NAMES: Tuple[str, ...] = (".pytest.ini", "pytest.toml", ".pytest.toml")


def _is_safe_pytest_positional(raw_node: str, root: Optional[Path]) -> bool:
    path_part = raw_node.split("::", 1)[0]
    if not _is_safe_non_root_exec_path(path_part, root, relative_only=False):
        return False
    if _is_cabina_writable_target(path_part, root):
        return False
    base = _strip_dot_slash(path_part).rstrip("/").rsplit("/", 1)[-1].lower()
    ext = os.path.splitext(base)[1]
    if ext:
        return ext == ".py"
    return not _is_existing_non_ext_file(path_part, root, frozenset((".py",)))


def _is_safe_pytest_expr(val: str) -> bool:
    return bool(_PYTEST_SAFE_EXPR_RE.fullmatch(val)) and ".." not in val


def _is_safe_pytest_r_val(val: str) -> bool:
    return bool(_PYTEST_SAFE_R_SHORT_RE.fullmatch(f"-r{val}"))


_PYTEST_VAL_CHECKS: Dict[str, Callable[[str], object]] = {
    "--tb": frozenset(("auto", "long", "short", "line", "native", "no")).__contains__,
    "--color": frozenset(("yes", "no", "auto")).__contains__,
    "--capture": frozenset(("fd", "sys", "no", "tee-sys")).__contains__,
    "--show-capture": frozenset(("no", "stdout", "stderr", "log", "all")).__contains__,
    "--maxfail": _DIGITS_RE.fullmatch,
    "--durations": _DIGITS_RE.fullmatch,
    "--timeout": _DIGITS_RE.fullmatch,
    "-n": _PYTEST_SAFE_WORKERS_RE.fullmatch,
    "-r": _is_safe_pytest_r_val,
    "-k": _is_safe_pytest_expr,
    "-m": _is_safe_pytest_expr,
}


def _is_valid_pytest_val_for_flag(flag: str, val: str) -> bool:
    if _has_bad_path_syntax(val):
        return False
    fn = _PYTEST_VAL_CHECKS.get(flag)
    return bool(fn(val)) if fn is not None else False


def _is_bad_pytest_flag_tok(tok: str) -> bool:
    al = tok.lower()
    if tok == "--" or al in _BAD_PYTEST_EXACT or al.startswith(_BAD_PYTEST_PREFIXES):
        return True
    if "=" in tok and tok.startswith("--"):
        head, _, val = tok.partition("=")
        return not _is_valid_pytest_val_for_flag(head, val)
    if tok in _PYTEST_SAFE_BOOL_FLAGS or _PYTEST_SAFE_R_SHORT_RE.fullmatch(tok):
        return False
    if tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
        return not all(ch in _PYTEST_SAFE_SHORT_CHARS for ch in tok[1:])
    return True


def _is_safe_pytest_no_plugin(val: str) -> bool:
    return not _has_ctrl_char(val) and bool(_PYTEST_NO_PLUGIN_RE.fullmatch(val))


def _advance_pytest_p_flag(args: Sequence[str], idx: int, raw: str) -> int:
    if raw == "-p":
        if idx + 1 >= len(args):
            return -1
        return (idx + 2) if _is_safe_pytest_no_plugin(str(args[idx + 1])) else -1
    return (idx + 1) if _is_safe_pytest_no_plugin(raw[2:]) else -1


def _advance_pytest_val_flag(args: Sequence[str], idx: int, flag: str) -> int:
    if idx + 1 >= len(args):
        return -1
    return (idx + 2) if _is_valid_pytest_val_for_flag(flag, str(args[idx + 1])) else -1


def _has_bad_pytest_prefix_or_quote(raw: str) -> bool:
    return (
        not _BAD_RAW_PYTEST_CHARS.isdisjoint(raw)
        or raw.startswith(("@", "\\"))
        or _has_backslash_flag_escape(raw)
        or _has_unc_arg_value(raw)
    )


def _has_bad_raw_pytest_tok(raw: str) -> bool:
    if not raw or raw != raw.strip():
        return True
    return _has_ctrl_char(raw) or _has_bad_pytest_prefix_or_quote(raw)


def _has_shadow_pytest_cfg(root: Path) -> bool:
    return any(os.path.lexists(root / n) for n in _PYTEST_SHADOW_CONFIG_NAMES)


def _is_existing_safe_testpath(p: str, root: Path) -> bool:
    return (
        _is_safe_non_root_exec_path(p, root, relative_only=True)
        and not _is_cabina_writable_target(p, root)
        and (root / p).exists()
    )


def _pytest_ini_has_safe_testpaths(root: Path) -> bool:
    ini = root / "pytest.ini"
    if not ini.is_file() or _has_existing_reparse_chain(ini) or _has_shadow_pytest_cfg(root):
        return False
    cfg = configparser.ConfigParser()
    try:
        cfg.read(ini, encoding="utf-8-sig")
    except (OSError, configparser.Error, UnicodeDecodeError):
        return False
    raw_tp = cfg.get("pytest", "testpaths", fallback="").strip()
    parts = [p for p in raw_tp.split() if p]
    return bool(parts) and all(_is_existing_safe_testpath(p, root) for p in parts)


def _is_unpromoted_root_entry(name: str, is_cabina: bool) -> bool:
    if name.startswith("."):
        return False
    return _has_unpromoted_segment(name) or (is_cabina and name.lower() in _CABINA_WRITABLE_DIRS)


def _dir_has_unpromoted_pytest_entry(names: Sequence[str], is_cab: bool) -> bool:
    has_alt_cfg = any(n.lower() in _PYTEST_ALT_CONFIG_NAMES for n in names)
    return any(
        _is_unpromoted_root_entry(n, is_cab) or (has_alt_cfg and n.lower() == ".staging")
        for n in names
    )


def _has_unsafe_bare_pytest_discovery(root: Optional[Path], low_args: Sequence[str]) -> bool:
    if root is None or any(a in ("-V", "--version", "-h", "--help") for a in low_args):
        return False
    is_cab = _is_cabina_workspace(root)
    try:
        names = [e.name for e in os.scandir(root)]
    except OSError:
        return True
    return _dir_has_unpromoted_pytest_entry(names, is_cab) and not _pytest_ini_has_safe_testpaths(
        root
    )


def _advance_pytest_arg(args: Sequence[str], idx: int, root: Optional[Path]) -> int:
    raw = str(args[idx])
    if _has_bad_raw_pytest_tok(raw):
        return -1
    if raw == "-p" or (raw.startswith("-p") and len(raw) > 2):
        return _advance_pytest_p_flag(args, idx, raw)
    if raw in _PYTEST_SAFE_VAL_FLAGS:
        return _advance_pytest_val_flag(args, idx, raw)
    if raw.startswith("-"):
        return -1 if _is_bad_pytest_flag_tok(raw) else (idx + 1)
    return (idx + 1) if _is_safe_pytest_positional(raw, root) else -1


def has_bad_pytest_flag_impl(low_args: Sequence[str], root: Optional[Path] = None) -> bool:
    """Return True if pytest args contain an unsafe flag, @argfile, or path escape."""
    idx, total, saw_pos = 0, len(low_args), False
    while idx < total:
        nxt = _advance_pytest_arg(low_args, idx, root)
        if nxt < 0:
            return True
        if not str(low_args[idx]).startswith("-"):
            saw_pos = True
        idx = nxt
    return not saw_pos and _has_unsafe_bare_pytest_discovery(root, low_args)


__all__ = ["_BAD_PYTEST_EXACT", "has_bad_pytest_flag_impl"]
