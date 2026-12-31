# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib fail-closed read-only verifier command allowlist for worker-fence/v1.
"""Fail-closed read-only verifier allowlist for worker-fence/v1 (pure stdlib, -I -S safe)."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Callable, Dict, FrozenSet, List, NamedTuple, Optional, Sequence, Tuple

from _internal.nk_hook_gate.worker_fence_ro_primitives import (
    SHELL_META_CHARS as _SHELL_META_CHARS,  # noqa: F401
    ValCheck as _ValCheck,
    has_backslash_flag_escape as _has_backslash_flag_escape,
    has_bad_path_segment as _has_bad_path_segment,
    has_ctrl_char as _has_ctrl_char,
    has_ctrl_or_meta as _has_ctrl_or_meta,
    has_existing_reparse_chain as _has_existing_reparse_chain,
    has_symlink_or_reparse_chain as _has_symlink_or_reparse_chain,
    has_unc_arg_value as _has_unc_arg_value,
    has_unpromoted_segment as _has_unpromoted_segment,
    is_cabina_writable_target as _is_cabina_writable_target,
    is_existing_non_ext_file as _is_existing_non_ext_file,
    is_half_abs_win_path as _is_half_abs_win_path,
    is_safe_non_root_exec_path as _is_safe_non_root_exec_path,
    is_safe_non_staging_path as _is_safe_non_staging_path,
    is_safe_path_token as _is_safe_path_token,
    is_safe_pinned_target as _is_safe_pinned_target,
    is_within as _is_within,
    rel_segments_in_root as _rel_segments_in_root,
    strip_dot_slash as _strip_dot_slash,
    tokenize_strict_shell as _tokenize_strict_shell,
    val_alnum_ver as _val_alnum_ver,
    val_csv_str as _val_csv_str,
    val_digits as _val_digits,
    val_follow_imports as _val_follow_imports,
    val_mod_name as _val_mod_name,
    val_no_at as _val_no_at,
    val_py_ver as _val_py_ver,
    val_rel_path_no_staging as _val_rel_path_no_staging,
    val_ruff_rules as _val_ruff_rules,
    val_safe_path as _val_safe_path,
    val_safe_path_no_staging as _val_safe_path_no_staging,
    val_shard as _val_shard,
    val_slug as _val_slug,
    val_target_or_all as _val_target_or_all,
    val_word_fmt as _val_word_fmt,
)
from _internal.nk_hook_gate.worker_fence_ro_pytest import (
    _BAD_PYTEST_EXACT as _BAD_PYTEST_EXACT,  # noqa: F401
    has_bad_pytest_flag_impl,
)

_GLOBAL_BAD_FLAGS = frozenset(("--toolexec", "-toolexec", "--pre", "--python-executable"))
_GLOBAL_BAD_PREFIXES: Tuple[str, ...] = tuple(f"{f}=" for f in sorted(_GLOBAL_BAD_FLAGS))
_RO_SIMPLE_VERBS: FrozenSet[str] = frozenset(
    (
        "cat",
        "type",
        "gc",
        "get-content",
        "gci",
        "get-childitem",
        "dir",
        "ls",
        "rg",
        "grep",
        "findstr",
        "select-string",
        "sls",
        "get-filehash",
        "test-path",
        "sha256sum",
    )
)
_RO_GIT_SUBCMDS: FrozenSet[str] = frozenset(
    ("status", "diff", "log", "show", "rev-parse", "cat-file", "merge-base", "ls-files")
)
_BAD_GIT_PREFIXES: Tuple[str, ...] = (
    "--out",
    "--ext",
    "--textc",
    "--exec",
    "--open-files-in-p",
    "--git-dir",
    "--work-tree",
    "--attr-source",
    "--config",
)
_SAFE_PY_SHORT_FLAGS: FrozenSet[str] = frozenset(("I", "S", "B", "P", "u"))
_SAFE_PY_X_VALUES: FrozenSet[str] = frozenset(("utf8", "utf8=1"))
_PY_VERB_RE = re.compile(r"^(?:py|python(?:3(?:\.\d+)?)?)(?:\.exe)?\Z")
_PINNED_HUB_SCRIPTS: FrozenSet[str] = frozenset(("adr_engine.py", "ast_guard_validator.py"))
_PINNED_ASSET_SCRIPTS: FrozenSet[str] = frozenset(("build_assets.py", "build_platform_assets.py"))

_MYPY_CONFIG_BASENAMES: FrozenSet[str] = frozenset(
    ("mypy.ini", ".mypy.ini", "pyproject.toml", "setup.cfg")
)
_NODE_TEST_ALLOWED_EXTS: FrozenSet[str] = frozenset((".js", ".mjs", ".cjs", ".ts", ".mts", ".cts"))
_NODE_DISALLOWED_DIRS: FrozenSet[str] = frozenset(("nk_genome", "nk_docs_and_setup"))


def _is_safe_node_test_positional(tok: str, root: Optional[Path]) -> bool:
    if not _is_safe_non_root_exec_path(tok, root, relative_only=True):
        return False
    segs = _rel_segments_in_root(tok, root)
    if any(s in _NODE_DISALLOWED_DIRS for s in segs) or _is_cabina_writable_target(tok, root):
        return False
    base = _strip_dot_slash(tok).rstrip("/").rsplit("/", 1)[-1].lower()
    ext = os.path.splitext(base)[1]
    if ext:
        return ext in _NODE_TEST_ALLOWED_EXTS
    return not _is_existing_non_ext_file(tok, root, _NODE_TEST_ALLOWED_EXTS)


def _val_mypy_config_file(val: str, root: Optional[Path]) -> bool:
    if not _val_rel_path_no_staging(val, root) or _is_cabina_writable_target(val, root):
        return False
    return val.replace("\\", "/").rsplit("/", 1)[-1].lower() in _MYPY_CONFIG_BASENAMES


class _CliSpec(NamedTuple):
    bool_flags: FrozenSet[str]
    val_validators: Dict[str, _ValCheck]
    required_flag: str = ""
    allow_positional: bool = True
    positional_relative_only: bool = False
    flags_before_positional_only: bool = False
    require_positional: bool = False


_NODE_TEST_SPEC = _CliSpec(
    bool_flags=frozenset(("--test-only", "--test-force-exit")),
    val_validators={
        "--test-concurrency": _val_digits,
        "--test-timeout": _val_digits,
        "--test-shard": _val_shard,
        "--test-name-pattern": _val_no_at,
        "--test-skip-pattern": _val_no_at,
    },
    positional_relative_only=True,
    flags_before_positional_only=True,
    require_positional=True,
)

_RUFF_CHECK_SPEC = _CliSpec(
    bool_flags=frozenset(
        (
            "--no-fix",
            "--no-cache",
            "--isolated",
            "-q",
            "--quiet",
            "-v",
            "--verbose",
            "--statistics",
            "--diff",
            "--exit-zero",
            "--no-respect-gitignore",
        )
    ),
    val_validators={
        "--output-format": _val_word_fmt,
        "--select": _val_ruff_rules,
        "--ignore": _val_ruff_rules,
        "--extend-select": _val_ruff_rules,
        "--extend-ignore": _val_ruff_rules,
        "--line-length": _val_digits,
        "--target-version": _val_alnum_ver,
    },
    required_flag="--no-fix",
)

_RUFF_FORMAT_SPEC = _CliSpec(
    bool_flags=frozenset(
        ("--check", "--diff", "--no-cache", "--isolated", "-q", "--quiet", "-v", "--verbose")
    ),
    val_validators={"--line-length": _val_digits, "--target-version": _val_alnum_ver},
    required_flag="--check",
)

_MYPY_SPEC = _CliSpec(
    bool_flags=frozenset(
        (
            "--no-incremental",
            "--ignore-missing-imports",
            "--strict",
            "--no-error-summary",
            "--show-error-codes",
            "--no-color-output",
            "--hide-error-context",
            "--pretty",
            "--explicit-package-bases",
            "--namespace-packages",
            "--check-untyped-defs",
            "--disallow-untyped-defs",
            "--warn-unused-ignores",
            "--warn-redundant-casts",
            "--no-site-packages",
            "--no-implicit-optional",
            "--strict-optional",
        )
    ),
    val_validators={
        "--follow-imports": _val_follow_imports,
        "--python-version": _val_py_ver,
        "--config-file": _val_mypy_config_file,
        "-p": _val_mod_name,
        "--package": _val_mod_name,
        "-m": _val_mod_name,
        "--module": _val_mod_name,
        "--exclude": _val_no_at,
    },
    required_flag="--no-incremental",
)

_ADR_ENGINE_SPEC = _CliSpec(
    bool_flags=frozenset(("--verify", "--check-invariants", "--json", "--overlay-staging")),
    val_validators={"--root": _val_safe_path_no_staging, "--lane-id": _val_slug},
    required_flag="--verify",
    allow_positional=False,
)

_AST_GUARD_SPEC = _CliSpec(
    bool_flags=frozenset(
        (
            "--audit-tests",
            "--audit-golfing",
            "--external-app",
            "--quality-diff",
            "--allow-expansion",
            "--json",
            "--overlay-staging",
        )
    ),
    val_validators={
        "--target": _val_target_or_all,
        "--root": _val_safe_path_no_staging,
        "--lane-id": _val_slug,
        "--stage-dir": _val_safe_path,
        "--allowed-files": _val_csv_str,
        "--allowed-mutations": _val_csv_str,
    },
    required_flag="--target",
    allow_positional=False,
)

_ASSET_CHECK_SPEC = _CliSpec(
    bool_flags=frozenset(("--check", "--json", "--verbose", "-v", "--quiet", "-q", "--strict")),
    val_validators={"--root": _val_safe_path_no_staging},
    required_flag="--check",
    allow_positional=False,
)


def _extract_flag_val(args: Sequence[str], idx: int) -> Tuple[str, Optional[str], int]:
    tok = args[idx]
    if "=" in tok and tok.startswith("--"):
        flag, _, raw_val = tok.partition("=")
        return flag, raw_val, 1
    if idx + 1 < len(args):
        return tok, args[idx + 1], 2
    return tok, None, 1


def _consume_cli_flag(
    args: Sequence[str],
    idx: int,
    spec: _CliSpec,
    root: Optional[Path],
) -> Tuple[int, bool]:
    tok = args[idx]
    flag = tok.partition("=")[0] if tok.startswith("--") else tok
    if "=" not in tok and flag in spec.bool_flags:
        return idx + 1, flag == spec.required_flag
    validator = spec.val_validators.get(flag)
    if validator is None:
        return -1, False
    _, val, step = _extract_flag_val(args, idx)
    if val is None or not validator(val, root):
        return -1, False
    return idx + step, flag == spec.required_flag


def _is_safe_cli_positional(tok: str, spec: _CliSpec, root: Optional[Path]) -> bool:
    if spec is _NODE_TEST_SPEC:
        return _is_safe_node_test_positional(tok, root)
    if spec is _MYPY_SPEC:
        rel_only = spec.positional_relative_only
        return _is_safe_non_staging_path(
            tok, root, relative_only=rel_only
        ) and not _is_cabina_writable_target(tok, root)
    return _is_safe_path_token(tok, root, relative_only=spec.positional_relative_only)


def _cli_spec_satisfied(saw_req: bool, seen_pos: bool, spec: _CliSpec) -> bool:
    return saw_req and (seen_pos or not spec.require_positional)


def _consume_cli_flag_checked(
    args: Sequence[str],
    idx: int,
    spec: _CliSpec,
    root: Optional[Path],
    seen_pos: bool,
) -> Tuple[int, bool]:
    if seen_pos and spec.flags_before_positional_only:
        return -1, False
    return _consume_cli_flag(args, idx, spec, root)


def _check_positive_cli(args: Sequence[str], spec: _CliSpec, root: Optional[Path]) -> bool:
    saw_req, seen_pos = not spec.required_flag, False
    idx, total = 0, len(args)
    while idx < total:
        tok = args[idx]
        if tok.startswith("-"):
            nxt, hit_req = _consume_cli_flag_checked(args, idx, spec, root, seen_pos)
            if nxt < 0:
                return False
            saw_req = saw_req or hit_req
            idx = nxt
            continue
        if not spec.allow_positional:
            return False
        if not _is_safe_cli_positional(tok, spec, root):
            return False
        seen_pos = True
        idx += 1
    return _cli_spec_satisfied(saw_req, seen_pos, spec)


def _trusted_hub_scripts_dir() -> Path:
    res = Path(__file__).resolve()
    low = [part.lower() for part in res.parts]
    if ".staging" in low:
        idx = low.index(".staging")
        hub_root = Path(*res.parts[:idx]) if idx else res.parent
        return (hub_root / "scripts").resolve(strict=False)
    return res.parents[2].resolve(strict=False)


def _match_abs_pinned_hub(cand: Path, name: str, root: Optional[Path]) -> Optional[str]:
    if _is_safe_pinned_target(cand, _trusted_hub_scripts_dir() / name, None):
        return name
    if root is not None and _is_safe_pinned_target(cand, root / "scripts" / name, root):
        return name
    return None


def _match_pinned_hub_script(raw_script: str, root: Optional[Path]) -> Optional[str]:
    if not _is_safe_path_token(raw_script, None, relative_only=False):
        return None
    norm = _strip_dot_slash(raw_script)
    name = norm.rsplit("/", 1)[-1].lower()
    if name not in _PINNED_HUB_SCRIPTS:
        return None
    if norm.lower() == f"scripts/{name}":
        ok = root is None or _is_safe_pinned_target(root / norm, root / "scripts" / name, root)
        return name if ok else None
    cand = Path(raw_script)
    return _match_abs_pinned_hub(cand, name, root) if cand.is_absolute() else None


def _match_abs_pinned_asset(cand: Path, name: str, root: Path) -> Optional[str]:
    for sub in ("", "scripts", "tools"):
        expected = root / sub / name if sub else root / name
        if _is_safe_pinned_target(cand, expected, root):
            return name
    return None


def _match_pinned_asset_script(raw_script: str, root: Optional[Path]) -> Optional[str]:
    if not _is_safe_path_token(raw_script, None, relative_only=False):
        return None
    norm = _strip_dot_slash(raw_script)
    name = norm.rsplit("/", 1)[-1].lower()
    if name not in _PINNED_ASSET_SCRIPTS:
        return None
    if norm.lower() in (name, f"scripts/{name}", f"tools/{name}"):
        ok = root is None or _is_safe_pinned_target(root / norm, root / norm, root)
        return name if ok else None
    cand = Path(raw_script)
    if root is None or not cand.is_absolute():
        return None
    return _match_abs_pinned_asset(cand, name, root)


def _consume_python_x_flag(args: Sequence[str], idx: int) -> int:
    tok = args[idx]
    if tok == "-X":
        if idx + 1 < len(args) and args[idx + 1].lower() in _SAFE_PY_X_VALUES:
            return idx + 2
        return -1
    if tok.startswith("-X") and len(tok) > 2:
        return (idx + 1) if tok[2:].lower() in _SAFE_PY_X_VALUES else -1
    return -1


def _parse_safe_python_flags(args: Sequence[str]) -> Optional[int]:
    idx, total = 0, len(args)
    while idx < total:
        tok = args[idx]
        if tok == "-m" or not tok.startswith("-"):
            return idx
        if tok.startswith("-X"):
            nxt = _consume_python_x_flag(args, idx)
            if nxt < 0:
                return None
            idx = nxt
            continue
        if tok.startswith("--") or len(tok) < 2:
            return None
        if not all(ch in _SAFE_PY_SHORT_FLAGS for ch in tok[1:]):
            return None
        idx += 1
    return None


def _is_safe_ruff_ro(args: Sequence[str], root: Optional[Path]) -> bool:
    if not args:
        return False
    spec = {"check": _RUFF_CHECK_SPEC, "format": _RUFF_FORMAT_SPEC}.get(args[0])
    return spec is not None and _check_positive_cli(args[1:], spec, root)


def _is_safe_node_ro(args: Sequence[str], root: Optional[Path]) -> bool:
    if not args or args[0] != "--test":
        return False
    return _check_positive_cli(args[1:], _NODE_TEST_SPEC, root)


def _is_safe_python_module_ro(mod_args: Sequence[str], root: Optional[Path]) -> bool:
    if not mod_args:
        return False
    mod, rest = mod_args[0], mod_args[1:]
    if mod == "pytest":
        return not has_bad_pytest_flag_impl(rest, root=root)
    if mod == "ruff":
        return _is_safe_ruff_ro(rest, root)
    if mod == "mypy":
        return _check_positive_cli(rest, _MYPY_SPEC, root)
    return False


def _is_safe_pinned_script_ro(script: str, rest: Sequence[str], root: Optional[Path]) -> bool:
    hub_name = _match_pinned_hub_script(script, root)
    if hub_name == "adr_engine.py":
        return _check_positive_cli(rest, _ADR_ENGINE_SPEC, root)
    if hub_name == "ast_guard_validator.py":
        return _check_positive_cli(rest, _AST_GUARD_SPEC, root)
    if _match_pinned_asset_script(script, root) is not None:
        return _check_positive_cli(rest, _ASSET_CHECK_SPEC, root)
    return False


def _is_safe_python_ro(args: Sequence[str], root: Optional[Path]) -> bool:
    if list(args) in (["-V"], ["--version"]):
        return True
    idx = _parse_safe_python_flags(args)
    if idx is None or idx >= len(args):
        return False
    if args[idx] == "-m":
        return _is_safe_python_module_ro(args[idx + 1 :], root)
    return _is_safe_pinned_script_ro(args[idx], args[idx + 1 :], root)


def _is_bad_git_global_arg(arg: str) -> bool:
    if arg == "-c" or (arg.startswith("-c") and len(arg) > 2):
        return True
    return arg.lower().startswith(_BAD_GIT_PREFIXES)


def _advance_git_c_dir(
    raw_c: str, cur_dir: Optional[Path], root: Optional[Path]
) -> Tuple[bool, Optional[Path]]:
    if not _is_safe_non_staging_path(raw_c, cur_dir):
        return False, None
    if root is None or cur_dir is None:
        return True, None
    tp = Path(raw_c)
    next_dir = tp if tp.is_absolute() else (cur_dir / tp)
    if _has_existing_reparse_chain(next_dir) or not _is_within(next_dir, root):
        return False, None
    res = next_dir.resolve(strict=False)
    rel = res.relative_to(root.resolve(strict=False)).as_posix()
    blocked = _has_unpromoted_segment(rel) or _is_cabina_writable_target(rel, root)
    return (False, None) if blocked else (True, res)


def _skip_git_global_opts(args: Sequence[str], root: Optional[Path]) -> int:
    idx, cur_dir = 0, root
    while idx < len(args) and args[idx] in ("-C", "--no-pager"):
        if args[idx] == "--no-pager":
            idx += 1
            continue
        if idx + 1 >= len(args):
            return -1
        ok, cur_dir = _advance_git_c_dir(args[idx + 1], cur_dir, root)
        if not ok:
            return -1
        idx += 2
    return idx


def _is_bad_git_subcmd_arg(sub: str, arg: str) -> bool:
    al = arg.lower()
    if al == "-o" or al.startswith(("-o=", *_BAD_GIT_PREFIXES)):
        return True
    return sub == "cat-file" and al.startswith(("--fi", "--t"))


def _is_safe_git_ro(args: Sequence[str], root: Optional[Path]) -> bool:
    if any(_is_bad_git_global_arg(a) for a in args):
        return False
    idx = _skip_git_global_opts(args, root)
    if idx < 0 or idx >= len(args) or args[idx].lower() not in _RO_GIT_SUBCMDS:
        return False
    sub = args[idx].lower()
    return not any(_is_bad_git_subcmd_arg(sub, a) for a in args[idx + 1 :])


def _is_safe_simple_verb_ro(verb: str, args: Sequence[str]) -> bool:
    if verb != "rg":
        return True
    for arg in args:
        al = arg.lower()
        if al in ("--pre", "--hostname-bin") or al.startswith(("--pre=", "--hostname-bin=")):
            return False
    return True


def _has_forbidden_global_tok(tok: str) -> bool:
    if (
        not tok
        or tok.startswith(("@", "\\"))
        or _has_backslash_flag_escape(tok)
        or _has_unc_arg_value(tok)
    ):
        return True
    low = tok.lower()
    if low in _GLOBAL_BAD_FLAGS or low.startswith(_GLOBAL_BAD_PREFIXES):
        return True
    return "=" in tok and tok.startswith("--") and tok.partition("=")[2].startswith("@")


def _has_bad_verb_chars(verb_raw: str) -> bool:
    if not verb_raw or verb_raw != verb_raw.strip() or _has_ctrl_char(verb_raw):
        return True
    return any(ch in verb_raw for ch in ('"', "'", "@")) or ".." in verb_raw


def _validate_path_verb(verb_raw: str) -> Optional[str]:
    norm = verb_raw.replace("\\", "/")
    if (
        norm.startswith("//")
        or _is_half_abs_win_path(norm, verb_raw, None)
        or _has_bad_path_segment(norm.split("/"), False)
    ):
        return None
    p = Path(verb_raw)
    if not p.is_absolute():
        return None
    try:
        same = p.resolve(strict=False) == Path(sys.executable).resolve(strict=False)
        is_exact_sys_exe = os.path.normcase(os.path.normpath(str(p))) == os.path.normcase(
            os.path.normpath(sys.executable)
        )
    except OSError:
        return None
    if not same:
        return None
    if not is_exact_sys_exe and _has_symlink_or_reparse_chain(p):
        return None
    return p.name.lower()


def _validate_verb_raw(verb_raw: str) -> Optional[str]:
    if _has_bad_verb_chars(verb_raw):
        return None
    if not any(sep in verb_raw for sep in ("/", "\\", ":")):
        if verb_raw.startswith(".") or verb_raw.endswith((".", " ")):
            return None
        return verb_raw.lower()
    return _validate_path_verb(verb_raw)


def _strict_unquote_tokens(raw: str) -> Optional[List[str]]:
    return _tokenize_strict_shell(raw)


def _tokenize_and_global_guard(cmd: str) -> Optional[Tuple[str, List[str]]]:
    orig = str(cmd or "")
    raw = orig.strip()
    if not raw or '\\"' in orig or _has_ctrl_or_meta(orig):
        return None
    toks = _strict_unquote_tokens(raw)
    if not toks:
        return None
    verb = _validate_verb_raw(toks[0])
    args = toks[1:]
    if verb is None or any(_has_forbidden_global_tok(a) for a in args):
        return None
    return verb, args


def _is_safe_pytest_ro(args: Sequence[str], root: Optional[Path]) -> bool:
    return not has_bad_pytest_flag_impl(args, root=root)


def _is_safe_mypy_ro(args: Sequence[str], root: Optional[Path]) -> bool:
    return _check_positive_cli(args, _MYPY_SPEC, root)


_RO_VERB_DISPATCH: Dict[str, Callable[[Sequence[str], Optional[Path]], bool]] = {
    "pytest": _is_safe_pytest_ro,
    "node": _is_safe_node_ro,
    "ruff": _is_safe_ruff_ro,
    "mypy": _is_safe_mypy_ro,
    "git": _is_safe_git_ro,
}


def is_cmd_safe_ro_impl(cmd: str, root: Optional[Path] = None) -> bool:
    """Fail-closed allowlist of single pure read-only commands for readonly fences."""
    parsed = _tokenize_and_global_guard(cmd)
    if parsed is None:
        return False
    verb, args = parsed
    base = verb[:-4] if verb.endswith(".exe") else verb
    handler = _RO_VERB_DISPATCH.get(base)
    if handler is not None:
        return handler(args, root)
    if _PY_VERB_RE.fullmatch(verb):
        return _is_safe_python_ro(args, root)
    if verb in _RO_SIMPLE_VERBS:
        return _is_safe_simple_verb_ro(verb, args)
    return False


__all__ = ["has_bad_pytest_flag_impl", "is_cmd_safe_ro_impl"]
