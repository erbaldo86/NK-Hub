# -*- coding: utf-8 -*-
"""Sandbox isolata per la prova eseguibile (M5 executable_proof_rate) di NK-Verify v7.

Modulo: scripts/_internal/nk_verify_engine/prover_sandbox.py
"""

from __future__ import annotations

import ast
import math
import os
import shutil
import site
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import AbstractSet, Any, Dict, Mapping, Optional, Sequence

from _internal.dast_sandbox_runner import _BUILDER_STRIP_PATHS
from _internal.nk_common.io import is_reparse_entry
from _internal.dast_sandbox_runner.sandbox_fs import ShadowSandbox, _strip_builder_holdouts_from_sandbox
from _internal.dast_sandbox_runner.win32_job import _run_job_isolated_subprocess

_PROFILE_ENV_KEYS = frozenset(("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "HOMEDRIVE", "HOMEPATH"))
_SAFE_ENV_ALLOWLIST = frozenset((
    "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "HOME", "USERPROFILE", "LOCALAPPDATA",
    "APPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "COMMONPROGRAMFILES",
    "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TZ", "NO_COLOR", "OS", "SYSTEMDRIVE", "HOMEDRIVE", "HOMEPATH",
))
_ALLOWED_SAFE_IMPORTS = frozenset(("__future__", "abc", "array", "base64", "binascii", "bisect", "calendar", "cmath", "collections", "copy", "csv", "dataclasses", "datetime", "decimal", "difflib", "enum", "fractions", "functools", "graphlib", "hashlib", "heapq", "hmac", "html", "ipaddress", "itertools", "json", "math", "numbers", "pprint", "queue", "random", "re", "secrets", "statistics", "struct", "textwrap", "time", "typing", "unicodedata", "uuid", "warnings", "zlib"))
_BLOCKED_WS_NAMES = frozenset(("conftest", "_nk_prover_boot", "repro_test", "sitecustomize", "usercustomize", "pytest"))
_BLOCKED_SYMBOLS = frozenset(("exec", "eval", "compile", "__import__", "__builtins__", "__loader__", "__spec__", "__subclasses__", "__globals__", "__code__", "__class__", "__bases__", "__mro__", "__dict__", "__getattribute__", "__traceback__", "__closure__", "__func__", "__self__", "__wrapped__", "__reduce__", "__reduce_ex__", "gi_frame", "cr_frame", "ag_frame", "tb_frame", "f_builtins", "f_globals", "f_locals", "f_back", "f_code", "getattr", "setattr", "delattr", "globals", "locals", "vars", "breakpoint", "input", "open", "import_module", "system", "popen", "remove", "unlink", "rmdir", "rename", "chmod", "chown", "mkdir", "makedirs", "write_text", "write_bytes", "write", "writelines", "truncate", "touch", "symlink_to", "hardlink_to", "attrgetter", "itemgetter", "methodcaller", "importorskip", "read_text", "read_bytes", "CreateProcess", "dlopen", "dlsym", "addaudithook", "Formatter", "get_field", "vformat", "format", "format_map", "__fspath__", "_nk_audit", "os", "sys", "subprocess", "importlib", "builtins", "ctypes", "socket", "shutil", "pathlib", "io", "nt", "posix", "signal", "gc", "mmap", "sqlite3", "winreg", "_winapi"))
_SKIP_COPY_DIRS = frozenset((".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".staging", ".wal", ".aws", ".ssh", ".gnupg", ".kube"))
_SECRET_FILE_EXTS = frozenset((".key", ".pem", ".crt", ".ppk", ".kdbx", ".db", ".sqlite", ".sqlite3", ".tfvars", ".db-wal", ".db-shm", ".db-journal", ".sqlite-wal", ".sqlite-shm", ".sqlite-journal", ".sqlite3-wal", ".sqlite3-shm", ".sqlite3-journal", ".pfx", ".p12", ".jks", ".pth"))
_SECRET_FILE_NAMES = frozenset(("sitecustomize.py", "usercustomize.py", ".envrc", ".npmrc", ".pypirc", ".netrc", ".git-credentials", "terraform.tfstate", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"))
_HARD_REPRO_ERRS = ("NameError:", "ImportError:", "ModuleNotFoundError:", "No module named ", "SyntaxError:", "IndentationError:", "TabError:", "FixtureLookupError:", "FileNotFoundError:", "PermissionError:")
_SOFT_REPRO_ERRS = ("UnboundLocalError:", "TypeError:", "ValueError:", "KeyError:", "AttributeError:", "IndexError:", "RuntimeError:", "ZeroDivisionError:")
_SANDBOX_BOOTSTRAP = (
    "import os, pathlib, sys\n"
    "def _install():\n"
    "    _sep = os.sep\n"
    "    def _stx(s):\n"
    "        if s[:8].lower() == '\\\\\\\\?\\\\unc\\\\': return '\\\\\\\\' + s[8:]\n"
    "        return s[4:] if s.startswith('\\\\\\\\?\\\\') else s\n"
    "    def _nr(s): return _stx(str(pathlib.Path(s).resolve()).replace('/', _sep)).lower().rstrip(_sep)\n"
    "    _sb = _nr(pathlib.Path(__file__).resolve().parent)\n"
    "    _v = f'python{sys.version_info[0]}.{sys.version_info[1]}'\n"
    "    _sp = [p for b in (sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix) if b for p in (os.path.join(b, 'Lib', 'site-packages'), os.path.join(b, 'lib', _v, 'site-packages')) if os.path.isdir(p)]\n"
    "    _usp = sys.argv[4] if len(sys.argv) > 4 and sys.argv[4] and os.path.isdir(sys.argv[4]) else ''\n"
    "    _rr = tuple(dict.fromkeys([_sb, *(_nr(p) for p in (sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix, *_sp, *([_usp] if _usp else [])) if p)]))\n"
    "    _be = frozenset(('webbrowser.open', 'subprocess.Popen', '_winapi.CreateProcess', '_winapi.CreateJunction', '_posixsubprocess.fork_exec', 'os.system', 'os.posix_spawn', 'os.startfile', 'os.kill', 'os.fork', 'os.forkpty', 'mmap.__new__', 'sys.addaudithook', 'gc.get_objects', 'gc.get_referents', 'gc.get_referrers', 'sys._current_frames'))\n"
    "    _bp = ('winreg.', '_winapi.', 'os.exec', 'os.spawn', 'socket.', 'urllib.', 'ftplib.', 'smtplib.', 'ctypes.', 'sqlite3.')\n"
    "    _oe, _te, _de = frozenset(('os.remove', 'os.unlink', 'os.rmdir', 'os.mkdir', 'os.chmod', 'os.chown', 'os.truncate', 'os.utime', 'shutil.rmtree')), frozenset(('os.rename', 'os.replace', 'os.link', 'os.symlink')), frozenset(('os.listdir', 'os.scandir'))\n"
    "    _wf = getattr(os, 'O_WRONLY', 1) | getattr(os, 'O_RDWR', 2) | getattr(os, 'O_CREAT', 64) | getattr(os, 'O_TRUNC', 512) | getattr(os, 'O_APPEND', 1024)\n"
    "    _dn = frozenset((os.devnull.replace('/', _sep).lower(), '\\\\\\\\.\\\\nul', 'nul'))\n"
    "    if os.name == 'nt':\n"
    "        import nt as _nt\n"
    "        _gfp, _gfn = _nt._getfullpathname, _nt._getfinalpathname\n"
    "        if _gfn is None or _gfp is os.path.abspath: raise RuntimeError('NK_PROVER_SANDBOX_NT_MISSING')\n"
    "    else:\n"
    "        _gfp, _gfn = os.path.realpath, None\n"
    "    _j, _sp_p = os.path.join, os.path.split\n"
    "    def _res_anc(rs, _gfn=_gfn, _j=_j, _sp_p=_sp_p, _OS=OSError):\n"
    "        cur, tail = rs, []\n"
    "        for _ in range(64):\n"
    "            try:\n"
    "                base = _gfn(cur)\n"
    "                return _j(base, *tail[::-1]) if tail else base\n"
    "            except _OS:\n"
    "                par, nm = _sp_p(cur)\n"
    "                if not nm or nm == '..' or par == cur: return ''\n"
    "                if nm != '.': tail.append(nm)\n"
    "                cur = par\n"
    "        return ''\n"
    "    def _h(ev, args, _be=_be, _bp=_bp, _oe=_oe, _te=_te, _de=_de, _sb=_sb, _rr=_rr, _dn=_dn, _wf=_wf, _sep=_sep, _ty=type, _st=str, _by=bytes, _in=int, _an=any, _ln=len, _bl=bool, _PE=PermissionError, _sw=str.startswith, _bsw=bytes.startswith, _lo=str.lower, _rep=str.replace, _rst=str.rstrip, _bd=bytes.decode, _cwd=os.getcwd, _gfp=_gfp, _gfn=_gfn, _ra=_res_anc, _stx=_stx, _fsp=os.fspath):\n"
    "        if ev in _be or _sw(ev, _bp): raise _PE(f'NK_PROVER_SANDBOX_BLOCKED:{ev}').with_traceback(None)\n"
    "        if ev in ('os.putenv', 'os.unsetenv'):\n"
    "            if not args or not ((_ty(args[0]) is _st and _sw(args[0], 'PYTEST_')) or (_ty(args[0]) is _by and _bsw(args[0], b'PYTEST_'))): raise _PE(f'NK_PROVER_SANDBOX_BLOCKED:{ev}').with_traceback(None)\n"
    "            return\n"
    "        if ev == 'os.chdir':\n"
    "            if not args: raise _PE('NK_PROVER_SANDBOX_FS_BLOCKED:os.chdir').with_traceback(None)\n"
    "            _tgt, _mode, _tag = (args[0],), 1, 'NK_PROVER_SANDBOX_FS_BLOCKED:os.chdir'\n"
    "        elif ev in _oe or ev in _te:\n"
    "            if _ln(args) < (1 if ev in _oe else 2): raise _PE(f'NK_PROVER_SANDBOX_FS_BLOCKED:{ev}').with_traceback(None)\n"
    "            _tgt, _mode, _tag = ((args[0],) if ev in _oe else (args[0], args[1])), 1, f'NK_PROVER_SANDBOX_FS_BLOCKED:{ev}'\n"
    "        elif ev in _de:\n"
    "            _tgt, _mode, _tag = (args[0] if args and args[0] is not None else _cwd(),), 0, f'NK_PROVER_SANDBOX_DIR_BLOCKED:{ev}'\n"
    "        elif ev == 'open' and args:\n"
    "            if (_ln(args) >= 2 and args[1] is not None and _ty(args[1]) is not _st) or (_ln(args) >= 3 and args[2] is not None and _ty(args[2]) is not _in): raise _PE('NK_PROVER_SANDBOX_MODE_BLOCKED').with_traceback(None)\n"
    "            _iw = (_ln(args) >= 2 and _ty(args[1]) is _st and _an(c in args[1] for c in 'wax+')) or (_ln(args) >= 3 and _ty(args[2]) is _in and _bl(args[2] & _wf))\n"
    "            if _ty(args[0]) is _in:\n"
    "                if args[0] not in (0, 1, 2) or (_iw and args[0] == 0): raise _PE('NK_PROVER_SANDBOX_FD_BLOCKED').with_traceback(None)\n"
    "                return\n"
    "            _tgt, _mode, _tag = (args[0],), (2 if _iw else 3), ('NK_PROVER_SANDBOX_WRITE_BLOCKED' if _iw else 'NK_PROVER_SANDBOX_READ_BLOCKED')\n"
    "        else: return\n"
    "        for _rw in _tgt:\n"
    "            if _rw is None or _ty(_rw) is _in: raise _PE(_tag).with_traceback(None)\n"
    "            _rs = _rw if _ty(_rw) is _st else (_bd(_rw, 'utf-8', 'surrogateescape') if _ty(_rw) is _by else _fsp(_rw))\n"
    "            if _ty(_rs) is _by: _rs = _bd(_rs, 'utf-8', 'surrogateescape')\n"
    "            if _ty(_rs) is not _st: raise _PE(_tag).with_traceback(None)\n"
    "            if _mode >= 2 and _lo(_rep(_rs, '/', _sep)) in _dn: continue\n"
    "            _fp = _ra(_rs) if _gfn is not None else ''\n"
    "            if not _fp:\n"
    "                if _mode in (1, 2) and _gfn is not None: raise _PE(_tag).with_traceback(None)\n"
    "                _fp = _gfp(_rs)\n"
    "            _fp = _rst(_lo(_rep(_stx(_fp), '/', _sep)), _sep)\n"
    "            _ok = (_fp == _sb or _sw(_fp, _sb + _sep)) if _mode in (1, 2) else _an(_fp == _r or _sw(_fp, _r + _sep) for _r in _rr)\n"
    "            if not _ok: raise _PE(_tag).with_traceback(None)\n"
    "    sys.addaudithook(_h)\n"
    "    return _sp, _usp\n"
    "_sp, _usp = _install(); del _install\n"
    "os.environ['PYTEST_DISABLE_PLUGIN_AUTOLOAD'] = '1'\n"
    "for _p in dict.fromkeys([*_sp, *([_usp] if _usp else [])]):\n"
    "    if _p not in sys.path: sys.path.append(_p)\n"
    "import pytest\n"
    "if len(sys.argv) > 3 and sys.argv[3] and os.path.isdir(sys.argv[3]): sys.path.insert(0, sys.argv[3])\n"
    "_root = pathlib.Path(__file__).resolve().parent\n"
    "raise SystemExit(pytest.main(['-q', '--no-header', '--noconftest', '-p', 'no:cacheprovider', f'--rootdir={_root}', f'-c={_root / \"pytest.ini\"}', f'--basetemp={sys.argv[2]}', sys.argv[1]]))\n"
)
_MAX_OUTPUT_TAIL_CHARS, _DEFAULT_TIMEOUT_SEC, _MIN_TIMEOUT_SEC, _MAX_TIMEOUT_SEC = 2000, 15.0, 1.0, 60.0
_STATUS_KEYS = ("CONFIRMED_EXEC", "NOT_REPRODUCED", "PROVER_ERROR")


def build_sanitized_env(base_env: Optional[Mapping[str, str]] = None, *, strip_profile_dirs: bool = False) -> Dict[str, str]:
    """Costruisce un ambiente allowlist rimuovendo segreti e preservando le sole variabili sicure."""
    source = os.environ if base_env is None else base_env
    drop = _PROFILE_ENV_KEYS if strip_profile_dirs else frozenset()
    sanitized = {str(k): str(v) for k, v in source.items() if (uk := str(k).upper()) in _SAFE_ENV_ALLOWLIST and uk not in drop}
    sanitized["PYTHONDONTWRITEBYTECODE"] = "1"
    sanitized.setdefault("PYTHONUTF8", "1")
    return sanitized


def _is_secret_or_startup_file(fn: str) -> bool:
    fl = fn.lower()
    return fl == ".env" or fl.startswith((".env.", "credentials", "secrets.", "terraform.tfstate")) or fl in _SECRET_FILE_NAMES or Path(fl).suffix in _SECRET_FILE_EXTS


def _ignore_copy_entries(cur_dir: str, names: Sequence[str]) -> set[str]:
    base = Path(cur_dir)
    return {n for n in names if n.lower() in _SKIP_COPY_DIRS or _is_secret_or_startup_file(n) or is_reparse_entry(base / n)}


def _copy_filtered_workspace(root: Path, ws_dir: Path) -> None:
    shutil.copytree(root, ws_dir, symlinks=True, ignore=_ignore_copy_entries, dirs_exist_ok=True)


def _strip_sandbox_secrets(ws_dir: Path) -> bool:
    if not ws_dir.exists():
        return True
    walk_err: list[OSError] = []
    for dp, dns, fns in os.walk(ws_dir, followlinks=False, onerror=walk_err.append):
        for dname in [d for d in dns if d.lower() in _SKIP_COPY_DIRS or is_reparse_entry(Path(dp) / d)]:
            dpath = Path(dp) / dname
            try:
                dpath.unlink(missing_ok=True) if (dpath.is_symlink() or is_reparse_entry(dpath)) else shutil.rmtree(dpath)
            except OSError:
                return False
            dns.remove(dname)
        for fp in (Path(dp) / fn for fn in fns if _is_secret_or_startup_file(fn) or is_reparse_entry(Path(dp) / fn)):
            try:
                if not fp.is_symlink() and not is_reparse_entry(fp) and fp.exists():
                    os.chmod(fp, stat.S_IWRITE | stat.S_IREAD)
                fp.unlink(missing_ok=True)
            except OSError:
                return False
            if fp.is_symlink() or is_reparse_entry(fp) or fp.exists():
                return False
    return not walk_err


def _discover_workspace_modules(ws_dir: Path) -> frozenset[str]:
    mods: set[str] = set()
    if not ws_dir.is_dir():
        return frozenset()
    blocked = _BLOCKED_WS_NAMES | {s.lower() for s in _BLOCKED_SYMBOLS} | getattr(sys, "stdlib_module_names", frozenset())
    for child in ws_dir.iterdir():
        if child.name.lower() in _SKIP_COPY_DIRS:
            continue
        if child.is_file() and child.suffix.lower() == ".py":
            stem = child.stem
            if stem.isidentifier() and stem.lower() not in blocked:
                mods.add(stem)
        elif child.is_dir() and child.name.isidentifier() and child.name.lower() not in blocked:
            if (child / "__init__.py").is_file():
                mods.add(child.name)
    return frozenset(mods)


def _check_import_from(node: ast.ImportFrom, allowed: AbstractSet[str]) -> Optional[str]:
    if node.level > 0:
        return f"blocked relative import (level={node.level})"
    if not node.module:
        return "blocked empty import-from"
    top = node.module.split(".")[0]
    if top not in allowed:
        return f"blocked import: {node.module}"
    bad = next((a.name for a in node.names if a.name == "*" or a.name in _BLOCKED_SYMBOLS), "")
    return f"blocked import name: {bad}" if bad else None


def _check_ast_node(node: ast.AST, allowed: AbstractSet[str]) -> Optional[str]:
    if isinstance(node, ast.Import):
        bad = next((a.name.split(".")[0] for a in node.names if a.name.split(".")[0] not in allowed), "")
        return f"blocked import: {bad}" if bad else None
    if isinstance(node, ast.ImportFrom):
        return _check_import_from(node, allowed)
    if isinstance(node, ast.Name) and node.id in _BLOCKED_SYMBOLS:
        return f"blocked symbol: {node.id}"
    return f"blocked attribute: {node.attr}" if isinstance(node, ast.Attribute) and node.attr in _BLOCKED_SYMBOLS else None


def _check_repro_ast_safety(tree: ast.AST, allowed_modules: Optional[AbstractSet[str]] = None) -> Optional[str]:
    allowed = _ALLOWED_SAFE_IMPORTS if allowed_modules is None else (_ALLOWED_SAFE_IMPORTS | allowed_modules)
    return next((msg for node in ast.walk(tree) if (msg := _check_ast_node(node, allowed)) is not None), None)


def _decode_stream(raw: Any) -> str:
    return "" if raw is None else (raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw))


def _tail_text(raw: Any, max_chars: int = _MAX_OUTPUT_TAIL_CHARS) -> str:
    text = _decode_stream(raw)
    return text[-max_chars:] if len(text) > max_chars else text


def _error_result(message: str, *, duration_ms: int = 0, returncode: Optional[int] = None) -> Dict[str, Any]:
    return {"status": "PROVER_ERROR", "confirmed": False, "returncode": returncode, "stdout_tail": "", "stderr_tail": _tail_text(message), "duration_ms": duration_ms}


def _classify_exit_code(rc: int, out_text: str = "") -> tuple[str, bool]:
    if rc == 0:
        return "NOT_REPRODUCED", False
    if rc == 1:
        if any(err in out_text for err in _HARD_REPRO_ERRS):
            return "PROVER_ERROR", False
        has_assert = "AssertionError" in out_text or "NK_REPRO_ASSERT_FAIL" in out_text
        if not has_assert and any(err in out_text for err in _SOFT_REPRO_ERRS):
            return "PROVER_ERROR", False
        if has_assert:
            return "CONFIRMED_EXEC", True
        return "PROVER_ERROR", False
    return "PROVER_ERROR", False


def _build_prover_env(home_dir: Path) -> Dict[str, str]:
    env = build_sanitized_env(strip_profile_dirs=True)
    for k in ("PYTHONHOME", "VIRTUAL_ENV", "NODE_PATH"):
        env.pop(k, None)
    env.update(PYTHONPATH="", HOME=str(home_dir), USERPROFILE=str(home_dir), APPDATA=str(home_dir), LOCALAPPDATA=str(home_dir), TEMP=str(home_dir), TMP=str(home_dir), PYTHONDONTWRITEBYTECODE="1", NK_SANDBOX_READONLY="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", HTTP_PROXY="http://127.0.0.1:0", HTTPS_PROXY="http://127.0.0.1:0", http_proxy="http://127.0.0.1:0", https_proxy="http://127.0.0.1:0", ALL_PROXY="http://127.0.0.1:0", all_proxy="http://127.0.0.1:0", NO_PROXY="", no_proxy="")
    return env


def _normalize_timeout(timeout_sec: float) -> float:
    try:
        fv = float(timeout_sec)
    except (TypeError, ValueError):
        return _DEFAULT_TIMEOUT_SEC
    if not math.isfinite(fv) or fv <= 0.0:
        return _DEFAULT_TIMEOUT_SEC
    return max(_MIN_TIMEOUT_SEC, min(_MAX_TIMEOUT_SEC, fv))


def _run_sandbox_cmd(sb: Any, cmd: list[str], env: Dict[str, str], eff_timeout: float, run_fn: Any) -> Any:
    return _run_job_isolated_subprocess(cmd, sb.sandbox_dir, env, eff_timeout) if run_fn is None else run_fn(cmd, cwd=str(sb.sandbox_dir), env=env, capture_output=True, text=True, timeout=eff_timeout, check=False)


def _build_boot_cmd(boot_file: Path, repro_file: Path, home_dir: Path, ws_dir: Path, usp: Any) -> list[str]:
    return [sys.executable, "-I", "-S", "-B", "-u", "-X", "utf8", str(boot_file), str(repro_file), str(home_dir / "bt"), str(ws_dir), usp if isinstance(usp, str) and os.path.isdir(usp) else ""]


def execute_repro_test_in_sandbox(project_root: Path, test_code: str, *, timeout_sec: float = 15.0, run_fn: Any = None) -> Dict[str, Any]:
    """Runner defense-in-depth in ShadowSandbox (Job Object Win32, -I -S, AST allowlist, hook PEP 578 pre-import)."""
    t0 = time.monotonic()
    if not isinstance(test_code, str) or not test_code.strip():
        return _error_result("empty test_code")
    root = Path(project_root).resolve()
    if not root.is_dir():
        return _error_result(f"project_root does not exist: {root}")
    try:
        tree = ast.parse(test_code, filename="repro_test.py")
    except SyntaxError as exc:
        return _error_result(f"SyntaxError: {exc}", duration_ms=int((time.monotonic() - t0) * 1000))
    ws_mods = _discover_workspace_modules(root)
    if (blocked := _check_repro_ast_safety(tree, ws_mods)) is not None:
        return _error_result(f"SafetyError: {blocked}", duration_ms=int((time.monotonic() - t0) * 1000))
    eff_timeout = _normalize_timeout(timeout_sec)
    with ShadowSandbox() as sb:
        ws_dir, home_dir = sb.sandbox_dir / "workspace", sb.sandbox_dir / "home"
        try:
            _copy_filtered_workspace(root, ws_dir)
        except (OSError, shutil.Error) as exc:
            return _error_result(f"copy failed: {exc}", duration_ms=int((time.monotonic() - t0) * 1000))
        try:
            _strip_builder_holdouts_from_sandbox(ws_dir)
        except OSError as exc:
            return _error_result(f"holdout strip failed: {exc}", duration_ms=int((time.monotonic() - t0) * 1000))
        if any((ws_dir / rel).exists() for rel in _BUILDER_STRIP_PATHS) or not _strip_sandbox_secrets(ws_dir):
            return _error_result("holdout/secret strip incomplete", duration_ms=int((time.monotonic() - t0) * 1000))
        home_dir.mkdir(parents=True, exist_ok=True)
        env, usp = _build_prover_env(home_dir), site.getusersitepackages()
        sb.write_file("pytest.ini", "[pytest]\n")
        boot_file = sb.write_file("_nk_prover_boot.py", _SANDBOX_BOOTSTRAP)
        repro_file = sb.write_file("repro_test.py", test_code)
        cmd = _build_boot_cmd(boot_file, repro_file, home_dir, ws_dir, usp)
        try:
            proc = _run_sandbox_cmd(sb, cmd, env, eff_timeout, run_fn)
        except (subprocess.TimeoutExpired, OSError) as exc:
            return _error_result(f"{type(exc).__name__}: {exc}", duration_ms=int((time.monotonic() - t0) * 1000))
    raw_rc = getattr(proc, "returncode", None)
    if raw_rc is None:
        return _error_result("subprocess terminated without returncode", duration_ms=int((time.monotonic() - t0) * 1000))
    raw_out, raw_err = _decode_stream(getattr(proc, "stdout", "")), _decode_stream(getattr(proc, "stderr", ""))
    rc, stdout_tail, stderr_tail = int(raw_rc), _tail_text(raw_out), _tail_text(raw_err)
    status, confirmed = _classify_exit_code(rc, f"{raw_out}\n{raw_err}")
    ev_src = stdout_tail or stderr_tail
    return {"status": status, "confirmed": confirmed, "returncode": rc, "stdout_tail": stdout_tail, "stderr_tail": stderr_tail, "evidence": ev_src[-400:] if confirmed else "", "duration_ms": int((time.monotonic() - t0) * 1000)}


def summarize_prover_results(results: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Calcola M5 (`executable_proof_rate`) e il conteggio per stato sui risultati del prover."""
    counts, confirmed = {key: 0 for key in _STATUS_KEYS}, 0
    for item in results:
        status = str(item.get("status", ""))
        if not status and bool(item.get("confirmed")):
            status = "CONFIRMED_EXEC"
        if status in counts:
            counts[status] += 1
        else:
            counts["OTHER"] = counts.get("OTHER", 0) + 1
        if status == "CONFIRMED_EXEC":
            confirmed += 1
    total = len(results)
    return {"executable_proof_rate": round(confirmed / total, 4) if total > 0 else None, "confirmed": confirmed, "total_attempted": total, "counts": counts}
