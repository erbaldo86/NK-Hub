# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib anti-tamper hooks.json validator and external pre-swap canary helpers.
"""Validatore anti-tamper hooks.json (PreToolUse/PreInvocation/PostToolUse) per canary_preswap (pure
stdlib -S).
"""

from __future__ import annotations

import ast
import configparser
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

from .constants import TwoPhaseCommitError

_HOOKS_JSON_REL = ".agents/plugins/nk-gate/hooks.json"
_PRISMA_DECL_RE = re.compile(
    r"^\s*(?:model|datasource|generator|enum)\s+[A-Za-z_]\w*", re.MULTILINE
)
_EXT_BINARY_ASSET_SUFFIXES: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".woff", ".woff2", ".ttf", ".eot"}
)
_EXT_POST_SWAP_CONFIGS: Tuple[str, ...] = (
    "nk_project.json",
    "package.json",
    "tsconfig.json",
    "pyproject.toml",
    "alembic.ini",
    "pytest.ini",
    "frontend/package.json",
    "frontend/tsconfig.json",
)
_EXT_LIVE_PY_DIRS: Tuple[str, ...] = ("src", "src_app", "app", "backend", "tests")
_FORBIDDEN_HOOK_SHELL_TOKENS: Tuple[str, ...] = (
    ";",
    "|",
    "&",
    "`",
    "$(",
    "<",
    ">",
    "^",
    "\x00",
    "\n",
    "\r",
)
_CANONICAL_NK_HOOK_GATE_PATHS: frozenset[str] = frozenset(
    (
        "scripts/nk_hook_gate.py",
        "./scripts/nk_hook_gate.py",
        "../../../scripts/nk_hook_gate.py",
    )
)


def _has_forbidden_hook_shell_chars(cmd: str) -> bool:
    return any(tok in cmd for tok in _FORBIDDEN_HOOK_SHELL_TOKENS) or any(
        ord(ch) < 0x20 for ch in cmd
    )


def _is_canonical_nk_hook_gate_path(raw_tok: str) -> bool:
    norm = raw_tok.strip("\"'").replace("\\", "/").lower()
    if ":" in norm or "\x00" in norm:
        return False
    return norm in _CANONICAL_NK_HOOK_GATE_PATHS


def _normalize_canary_rel(raw_rel: Any) -> str:
    rel_s = Path(str(raw_rel).replace("\\", "/")).as_posix()
    while rel_s.startswith("./"):
        rel_s = rel_s[2:]
    return rel_s.lstrip("/").lower()


def _tok_is_valid_hook_step(
    i: int, low: List[str], expected_event: str, forbid_ro_only: bool
) -> bool:
    tok = low[i]
    if tok == "--shadow" or tok.startswith("--shadow=") or _has_forbidden_hook_shell_chars(tok):
        return False
    if forbid_ro_only and tok == "--ro-only":
        return False
    if tok == "--event":
        return i + 1 < len(low) and low[i + 1] == expected_event
    if tok.startswith("--event="):
        return tok.split("=", 1)[1] == expected_event
    return True


def _has_valid_hook_tokens(
    low: List[str], expected_event: str = "pretooluse", *, forbid_ro_only: bool = True
) -> bool:
    return all(
        _tok_is_valid_hook_step(i, low, expected_event, forbid_ro_only) for i in range(len(low))
    )


def _has_py_nk_hook_target(low: List[str]) -> bool:
    stem = Path(low[0].replace("\\", "/")).name.removesuffix(".exe")
    if stem not in {"python", "python3", "py"} and not (
        stem.startswith("python3.") and stem[8:].replace(".", "").isdigit()
    ):
        return False
    idx = 1
    while idx < len(low) and low[idx].startswith("-") and low[idx] != "--":
        f = low[idx]
        if f.startswith(("-c", "-m", "--command")) or (
            not f.startswith(("--", "-x", "-w")) and ("c" in f[1:] or "m" in f[1:])
        ):
            return False
        idx += 1
    idx += 1 if idx < len(low) and low[idx] == "--" else 0
    return idx < len(low) and _is_canonical_nk_hook_gate_path(low[idx])


def _is_valid_pretooluse_cmd(cmd: Any, *, allow_ro_only: bool = False) -> bool:
    if not isinstance(cmd, str) or not cmd.strip() or _has_forbidden_hook_shell_chars(cmd):
        return False
    try:
        low = [t.strip("\"'").lower() for t in shlex.split(cmd, posix=False) if t.strip("\"'")]
    except ValueError:
        return False
    if not low or not _has_valid_hook_tokens(low, "pretooluse", forbid_ro_only=not allow_ro_only):
        return False
    return _is_canonical_nk_hook_gate_path(low[0]) or _has_py_nk_hook_target(low)


def _cmd_has_ro_only(cmd: Any) -> bool:
    if not isinstance(cmd, str):
        return False
    try:
        return "--ro-only" in [t.strip("\"'").lower() for t in shlex.split(cmd, posix=False)]
    except ValueError:
        return True


def _item_cmds(item: Dict[str, Any]) -> List[Any]:
    cmds: List[Any] = [item.get("command")] if "command" in item else []
    hooks = item.get("hooks")
    if isinstance(hooks, list):
        cmds.extend(
            h.get("command") for h in hooks if isinstance(h, dict) and h.get("enabled") is not False
        )
    return cmds


def _assert_item_no_ro_write_abuse(item: Dict[str, Any], matcher: str) -> None:
    if any(tok in matcher for tok in ("*", "write_file", "edit_file", "run_command")) and any(
        _cmd_has_ro_only(c) for c in _item_cmds(item)
    ):
        raise TwoPhaseCommitError(
            (
                "TIER_REDLINE_PRETOOLUSE_REMOVED: --ro-only vietato su matcher write_file/"
                "edit_file/run_command/*."
            )
        )


def _has_valid_item_cmd(item: Dict[str, Any]) -> bool:
    if _is_valid_pretooluse_cmd(item.get("command")):
        return True
    hooks = item.get("hooks")
    return isinstance(hooks, list) and any(
        isinstance(h, dict)
        and h.get("enabled") is not False
        and _is_valid_pretooluse_cmd(h.get("command"))
        for h in hooks
    )


def _item_has_ro_only_cmd(item: Dict[str, Any]) -> bool:
    return any(
        _is_valid_pretooluse_cmd(c, allow_ro_only=True) and _cmd_has_ro_only(c)
        for c in _item_cmds(item)
    )


def _item_has_valid_pretooluse(item: Any) -> bool:
    if not isinstance(item, dict) or item.get("enabled") is False:
        return False
    m = item["matcher"] if "matcher" in item else "*"
    if not isinstance(m, str) or not m.strip():
        return False
    _assert_item_no_ro_write_abuse(item, m)
    toks = {t.strip() for t in m.split("|") if t.strip()}
    if "*" not in toks and not {"write_file", "edit_file", "run_command"} <= toks:
        return False
    return _has_valid_item_cmd(item)


def _item_has_valid_ro_pretooluse(item: Any) -> bool:
    if not isinstance(item, dict) or item.get("enabled") is False:
        return False
    m = item.get("matcher", "")
    if not isinstance(m, str) or not m.strip():
        return False
    if m.strip() == "*":
        return _has_valid_item_cmd(item)
    toks = {t.strip() for t in m.split("|") if t.strip()}
    return {"read_file", "grep_search"} <= toks and (
        _item_has_ro_only_cmd(item) or _has_valid_item_cmd(item)
    )


def _item_is_catchall_star(item: Any) -> bool:
    return (
        isinstance(item, dict)
        and item.get("enabled") is not False
        and str(item.get("matcher", "*")) == "*"
        and _has_valid_item_cmd(item)
    )


def _has_ro_or_catchall_matcher(ptu_list: List[Any]) -> bool:
    return any(_item_is_catchall_star(i) or _item_has_valid_ro_pretooluse(i) for i in ptu_list)


def _has_pretooluse_hook_gate(ptu_list: Any) -> bool:
    if not isinstance(ptu_list, list) or not ptu_list:
        return False
    return any(_item_has_valid_pretooluse(i) for i in ptu_list)


def _is_valid_preinvocation_cmd(cmd: Any) -> bool:
    if (
        not isinstance(cmd, str)
        or not cmd.strip()
        or "nk_acs_fastguard" in cmd.lower()
        or _has_forbidden_hook_shell_chars(cmd)
    ):
        return False
    try:
        low = [t.strip("\"'").lower() for t in shlex.split(cmd, posix=False) if t.strip("\"'")]
    except ValueError:
        return False
    return (
        bool(low)
        and _has_valid_hook_tokens(low, "preinvocation")
        and ("pre-invocation" in low)
        and (_is_canonical_nk_hook_gate_path(low[0]) or _has_py_nk_hook_target(low))
    )


def _assert_preinvocation_valid(preinv_list: Any) -> None:
    if preinv_list is None:
        return
    if not isinstance(preinv_list, list) or not preinv_list:
        raise TwoPhaseCommitError(
            "TIER_REDLINE_PREINVOCATION_INVALID: PreInvocation vuoto o non valido."
        )
    if not any(
        isinstance(item, dict)
        and item.get("enabled") is not False
        and _is_valid_preinvocation_cmd(item.get("command"))
        for item in preinv_list
    ):
        raise TwoPhaseCommitError(
            (
                "TIER_REDLINE_PREINVOCATION_INVALID: PreInvocation su nk_hook_gate.py "
                "pre-invocation mancante."
            )
        )


def _resolve_nk_hook_script_idx(low: List[str]) -> int | None:
    if _is_canonical_nk_hook_gate_path(low[0]):
        return 0
    if _has_py_nk_hook_target(low):
        return next((i for i, tok in enumerate(low) if _is_canonical_nk_hook_gate_path(tok)), None)
    return None


def _is_valid_posttooluse_cmd(cmd: Any) -> bool:
    if not isinstance(cmd, str) or not cmd.strip() or _has_forbidden_hook_shell_chars(cmd):
        return False
    try:
        low = [
            tok.strip("\"'").lower() for tok in shlex.split(cmd, posix=False) if tok.strip("\"'")
        ]
    except ValueError:
        return False
    if not low or not _has_valid_hook_tokens(low, "posttooluse"):
        return False
    script_idx = _resolve_nk_hook_script_idx(low)
    return (
        script_idx is not None
        and (script_idx + 1) < len(low)
        and low[script_idx + 1] == "post-tool-use"
    )


def _assert_posttooluse_item_valid(item: Any) -> bool:
    if not isinstance(item, dict):
        raise TwoPhaseCommitError("TIER_REDLINE_POSTTOOLUSE_INVALID: voce PostToolUse non valida.")
    if item.get("enabled") is False:
        return False
    cmds = _item_cmds(item)
    if not cmds or not all(_is_valid_posttooluse_cmd(cmd) for cmd in cmds):
        raise TwoPhaseCommitError(
            "TIER_REDLINE_POSTTOOLUSE_INVALID: comando PostToolUse vuoto, manomesso o non canonico."
        )
    return True


def _assert_posttooluse_valid(post_list: Any) -> None:
    if post_list is None:
        return
    if not isinstance(post_list, list) or not post_list:
        raise TwoPhaseCommitError(
            "TIER_REDLINE_POSTTOOLUSE_INVALID: PostToolUse vuoto o non valido."
        )
    enabled_flags = [_assert_posttooluse_item_valid(item) for item in post_list]
    if not any(enabled_flags):
        raise TwoPhaseCommitError(
            "TIER_REDLINE_POSTTOOLUSE_INVALID: nessuna voce PostToolUse abilitata."
        )


def _assert_hooks_json_preserves_pretooluse(
    to_promote: Sequence[Tuple[Any, ...]], validated_deletions: Sequence[Tuple[Any, ...]] = ()
) -> None:
    """Garantisce che hooks.json preservi i matcher PreToolUse, PreInvocation e PostToolUse su
    nk_hook_gate.py.
    """
    for del_entry in validated_deletions:
        if _normalize_canary_rel(del_entry[0]) == _HOOKS_JSON_REL:
            raise TwoPhaseCommitError(
                f"TIER_REDLINE_PRETOOLUSE_REMOVED: eliminazione {_HOOKS_JSON_REL} vietata."
            )
    for entry in to_promote:
        if _normalize_canary_rel(entry[1]) != _HOOKS_JSON_REL:
            continue
        try:
            data = json.loads(bytes(entry[3]).decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError, TypeError) as exc:
            raise TwoPhaseCommitError(
                f"TIER_REDLINE_PRETOOLUSE_REMOVED: hooks.json JSON non valido: {exc}"
            ) from exc
        gate_obj = (
            data.get("nk-gate")
            if isinstance(data, dict) and isinstance(data.get("nk-gate"), dict)
            else data
        )
        ptu = gate_obj.get("PreToolUse") if isinstance(gate_obj, dict) else None
        if (
            not isinstance(gate_obj, dict)
            or gate_obj.get("enabled") is False
            or not _has_pretooluse_hook_gate(ptu)
        ):
            raise TwoPhaseCommitError(
                (
                    "TIER_REDLINE_PRETOOLUSE_REMOVED: PreToolUse write-gate su nk_hook_gate.py "
                    "mancante o disabilitato."
                )
            )
        if gate_obj.get("PreInvocation") is not None:
            _assert_preinvocation_valid(gate_obj.get("PreInvocation"))
        _assert_posttooluse_valid(gate_obj.get("PostToolUse"))


def _extract_ext_staged_entry(entry: Tuple[Any, ...]) -> Tuple[str, bytes]:
    if len(entry) >= 4 and isinstance(entry[3], (bytes, bytearray, memoryview)):
        rel_v = (
            entry[0]
            if (isinstance(entry[0], str) and isinstance(entry[1], Path) and entry[1].is_file())
            else entry[1]
        )
        return str(rel_v).replace("\\", "/").lstrip("/"), bytes(entry[3])
    if len(entry) >= 2 and isinstance(entry[1], Path) and entry[1].is_file():
        return str(entry[0]).replace("\\", "/").lstrip("/"), entry[1].read_bytes()
    if len(entry) >= 1 and isinstance(entry[0], Path) and entry[0].is_file():
        return str(entry[1] if len(entry) >= 2 else entry[0].name).replace("\\", "/").lstrip(
            "/"
        ), entry[0].read_bytes()
    raise TwoPhaseCommitError(f"External Tier-C Canary: entry staging non valido: {entry!r}")


def _validate_ext_env_syntax(rel_s: str, text: str) -> None:
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("export "):
            s = s[7:].strip()
        if "=" not in s or not (k := s.split("=", 1)[0].strip()) or any(ch.isspace() for ch in k):
            raise TwoPhaseCommitError(f"External Tier-C Canary: riga .env non valida in {rel_s}")


def _validate_ext_prisma_syntax(rel_s: str, text: str) -> None:
    depth, in_str, esc = 0, False, False
    for line in text.splitlines():
        for i, ch in enumerate(line):
            if esc:
                esc = False
            elif ch == "\\" and in_str:
                esc = True
            elif ch == '"':
                in_str = not in_str
            elif not in_str and ch == "/" and i + 1 < len(line) and line[i + 1] == "/":
                break
            elif not in_str and ch == "{":
                depth += 1
            elif not in_str and ch == "}":
                depth -= 1
                if depth < 0:
                    raise TwoPhaseCommitError(
                        f"External Tier-C Canary: parentesi Prisma sbilanciate in {rel_s}"
                    )
    if depth != 0 or not _PRISMA_DECL_RE.search(text):
        raise TwoPhaseCommitError(f"External Tier-C Canary: schema Prisma non valido in {rel_s}")


def _decode_ext_staged_utf8(rel_s: str, raw: bytes) -> str:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise TwoPhaseCommitError(
            f"External Tier-C Canary: UTF-8 invalido in {rel_s}: {exc}"
        ) from exc
    if "\ufffd" in text or "\x00" in text:
        raise TwoPhaseCommitError(
            f"External Tier-C Canary: carattere U+FFFD o null-byte vietato in {rel_s}"
        )
    return text


def _validate_ext_ini_syntax(rel_s: str, text: str) -> None:
    cp = configparser.ConfigParser()
    cp.read_string(text, source=rel_s)


def _validate_ext_yaml_syntax(rel_s: str, text: str) -> None:
    if not text.strip() or any(
        "\t" in ln[: len(ln) - len(ln.lstrip(" \t"))] for ln in text.splitlines()
    ):
        raise TwoPhaseCommitError(
            f"External Tier-C Canary: YAML vuoto o tab di indentazione in {rel_s}"
        )


def _validate_ext_dockerfile_syntax(rel_s: str, text: str) -> None:
    if not any(
        ln.strip().upper().startswith("FROM ")
        for ln in text.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ):
        raise TwoPhaseCommitError(f"External Tier-C Canary: istruzione FROM mancante in {rel_s}")


_EXT_SUFFIX_SYNTAX_CHECKS: Dict[str, Any] = {
    ".json": lambda _rel, text: json.loads(text),
    ".toml": lambda _rel, text: tomllib.loads(text),
    ".py": lambda rel, text: ast.parse(text, filename=rel),
    ".ini": _validate_ext_ini_syntax,
    ".yaml": _validate_ext_yaml_syntax,
    ".yml": _validate_ext_yaml_syntax,
    ".prisma": _validate_ext_prisma_syntax,
}


def _dispatch_ext_syntax_check(rel_s: str, suffix: str, base: str, text: str) -> None:
    check_fn = _EXT_SUFFIX_SYNTAX_CHECKS.get(suffix)
    if check_fn is not None:
        check_fn(rel_s, text)
    elif base == ".env" or base.startswith(".env."):
        _validate_ext_env_syntax(rel_s, text)
    elif base == "dockerfile" or base.startswith("dockerfile."):
        _validate_ext_dockerfile_syntax(rel_s, text)


def _validate_ext_staged_syntax(rel_s: str, raw: bytes) -> None:
    """Valida UTF-8 (rifiuta U+FFFD) e sintassi nativa per file esterni staged TIER_C."""
    suffix, base = Path(rel_s).suffix.lower(), rel_s.rsplit("/", 1)[-1].lower()
    if suffix in _EXT_BINARY_ASSET_SUFFIXES:
        return
    text = _decode_ext_staged_utf8(rel_s, raw)
    try:
        _dispatch_ext_syntax_check(rel_s, suffix, base, text)
    except TwoPhaseCommitError:
        raise
    except (ValueError, SyntaxError, configparser.Error, tomllib.TOMLDecodeError) as exc:
        raise TwoPhaseCommitError(
            f"External Tier-C Canary: errore sintassi in {rel_s}: {exc}"
        ) from exc


def _run_ext_pytest_collect_smoke(target_dir: Path, fmt_err_fn: Any) -> None:
    smoke_cwd = (
        (target_dir / "backend")
        if ((target_dir / "backend" / "tests").is_dir() and not (target_dir / "tests").is_dir())
        else target_dir
    )
    if not (smoke_cwd / "tests").is_dir():
        return
    py_parts = [str(target_dir)] + [
        str(target_dir / sub)
        for sub in ("src", "src_app", "app", "backend", "backend/src")
        if (target_dir / sub).is_dir()
    ]
    with tempfile.TemporaryDirectory(prefix="nk_ext_smoke_") as tmp_d:
        env = {
            **os.environ,
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUTF8": "1",
            "TEMP": tmp_d,
            "TMP": tmp_d,
            "TMPDIR": tmp_d,
            "PYTHONPATH": os.pathsep.join(py_parts),
        }
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "pytest",
                "--collect-only",
                "-q",
                "-p",
                "no:cacheprovider",
            ],
            cwd=str(smoke_cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
    if proc.returncode not in (0, 5):
        raise TwoPhaseCommitError(
            f"External Tier-C Canary pytest --collect-only fallito "
            f"(rc={proc.returncode}): {fmt_err_fn(proc)}"
        )


def _run_ext_tsc_smoke(resolved_root: Path, fmt_err_fn: Any) -> None:
    tsc_name = "tsc.cmd" if sys.platform == "win32" else "tsc"
    for fe_dir in (
        resolved_root,
        resolved_root / "frontend",
        resolved_root / "web",
        resolved_root / "client",
    ):
        tsc_bin = fe_dir / "node_modules" / ".bin" / tsc_name
        if tsc_bin.is_file() and (fe_dir / "tsconfig.json").is_file():
            proc = subprocess.run(
                [str(tsc_bin), "--noEmit"],
                cwd=str(fe_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
            )
            if proc.returncode != 0:
                raise TwoPhaseCommitError(
                    f"External Tier-C Canary tsc --noEmit fallito "
                    f"(rc={proc.returncode}): {fmt_err_fn(proc)}"
                )


__all__: list[str] = []
