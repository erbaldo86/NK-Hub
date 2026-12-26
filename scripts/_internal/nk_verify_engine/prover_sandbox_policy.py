# [ROLE]: Static allowlists, blocklists, and PEP-578 bootstrap policy for NK-Verify prover sandbox.
"""Costanti di sicurezza e bootstrap PEP 578 per la sandbox isolata del prover NK-Verify v7."""

from __future__ import annotations

_ALLOWED_SAFE_IMPORTS = frozenset(
    (
        "__future__",
        "abc",
        "array",
        "base64",
        "binascii",
        "bisect",
        "calendar",
        "cmath",
        "collections",
        "copy",
        "csv",
        "dataclasses",
        "datetime",
        "decimal",
        "difflib",
        "enum",
        "fractions",
        "functools",
        "graphlib",
        "hashlib",
        "heapq",
        "hmac",
        "html",
        "ipaddress",
        "itertools",
        "json",
        "math",
        "numbers",
        "pprint",
        "queue",
        "random",
        "re",
        "secrets",
        "statistics",
        "struct",
        "textwrap",
        "time",
        "typing",
        "unicodedata",
        "uuid",
        "warnings",
        "zlib",
    )
)
_BLOCKED_WS_NAMES = frozenset(
    ("conftest", "_nk_prover_boot", "repro_test", "sitecustomize", "usercustomize", "pytest")
)
_BLOCKED_SYMBOLS = frozenset(
    (
        "exec",
        "eval",
        "compile",
        "__import__",
        "__builtins__",
        "__loader__",
        "__spec__",
        "__subclasses__",
        "__globals__",
        "__code__",
        "__class__",
        "__bases__",
        "__mro__",
        "__dict__",
        "__getattribute__",
        "__traceback__",
        "__closure__",
        "__func__",
        "__self__",
        "__wrapped__",
        "__reduce__",
        "__reduce_ex__",
        "gi_frame",
        "cr_frame",
        "ag_frame",
        "tb_frame",
        "f_builtins",
        "f_globals",
        "f_locals",
        "f_back",
        "f_code",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
        "breakpoint",
        "input",
        "open",
        "import_module",
        "system",
        "popen",
        "remove",
        "unlink",
        "rmdir",
        "rename",
        "chmod",
        "chown",
        "mkdir",
        "makedirs",
        "write_text",
        "write_bytes",
        "write",
        "writelines",
        "truncate",
        "touch",
        "symlink_to",
        "hardlink_to",
        "attrgetter",
        "itemgetter",
        "methodcaller",
        "importorskip",
        "read_text",
        "read_bytes",
        "CreateProcess",
        "dlopen",
        "dlsym",
        "addaudithook",
        "Formatter",
        "get_field",
        "vformat",
        "format",
        "format_map",
        "__fspath__",
        "_nk_audit",
        "os",
        "sys",
        "subprocess",
        "importlib",
        "builtins",
        "ctypes",
        "socket",
        "shutil",
        "pathlib",
        "io",
        "nt",
        "posix",
        "signal",
        "gc",
        "mmap",
        "sqlite3",
        "winreg",
        "_winapi",
    )
)
_SKIP_COPY_DIRS = frozenset(
    (
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".staging",
        ".wal",
        ".aws",
        ".ssh",
        ".gnupg",
        ".kube",
    )
)
_SECRET_FILE_EXTS = frozenset(
    (
        ".key",
        ".pem",
        ".crt",
        ".ppk",
        ".kdbx",
        ".db",
        ".sqlite",
        ".sqlite3",
        ".tfvars",
        ".db-wal",
        ".db-shm",
        ".db-journal",
        ".sqlite-wal",
        ".sqlite-shm",
        ".sqlite-journal",
        ".sqlite3-wal",
        ".sqlite3-shm",
        ".sqlite3-journal",
        ".pfx",
        ".p12",
        ".jks",
        ".pth",
    )
)
_SECRET_FILE_NAMES = frozenset(
    (
        "sitecustomize.py",
        "usercustomize.py",
        ".envrc",
        ".npmrc",
        ".pypirc",
        ".netrc",
        ".git-credentials",
        "terraform.tfstate",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "id_dsa",
    )
)
_HARD_REPRO_ERRS = (
    "NameError:",
    "ImportError:",
    "ModuleNotFoundError:",
    "No module named ",
    "SyntaxError:",
    "IndentationError:",
    "TabError:",
    "FixtureLookupError:",
    "FileNotFoundError:",
    "PermissionError:",
)
_SOFT_REPRO_ERRS = (
    "UnboundLocalError:",
    "TypeError:",
    "ValueError:",
    "KeyError:",
    "AttributeError:",
    "IndexError:",
    "RuntimeError:",
    "ZeroDivisionError:",
)
_SANDBOX_BOOTSTRAP = (
    "import os, pathlib, sys\n"
    "def _install():\n"
    "    _sep = os.sep\n"
    "    def _stx(s):\n"
    "        if s[:8].lower() == '\\\\\\\\?\\\\unc\\\\': return '\\\\\\\\' + s[8:]\n"
    "        return s[4:] if s.startswith('\\\\\\\\?\\\\') else s\n"
    "    def _nr(s): return _stx("
    "str(pathlib.Path(s).resolve()).replace('/', _sep)).lower().rstrip(_sep)\n"
    "    _sb = _nr(pathlib.Path(__file__).resolve().parent)\n"
    "    _v = f'python{sys.version_info[0]}.{sys.version_info[1]}'\n"
    "    _sp = [p for b in "
    "(sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix) if b "
    "for p in (os.path.join(b, 'Lib', 'site-packages'), "
    "os.path.join(b, 'lib', _v, 'site-packages')) if os.path.isdir(p)]\n"
    "    _usp = sys.argv[4] if len(sys.argv) > 4 and sys.argv[4] "
    "and os.path.isdir(sys.argv[4]) else ''\n"
    "    _rr = tuple(dict.fromkeys([_sb, *(_nr(p) for p in ("
    "sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix, "
    "*_sp, *([_usp] if _usp else [])) if p)]))\n"
    "    _be = frozenset(('webbrowser.open', 'subprocess.Popen', "
    "'_winapi.CreateProcess', '_winapi.CreateJunction', "
    "'_posixsubprocess.fork_exec', 'os.system', 'os.posix_spawn', "
    "'os.startfile', 'os.kill', 'os.fork', 'os.forkpty', 'mmap.__new__', "
    "'sys.addaudithook', 'gc.get_objects', 'gc.get_referents', "
    "'gc.get_referrers', 'sys._current_frames'))\n"
    "    _bp = ('winreg.', '_winapi.', 'os.exec', 'os.spawn', 'socket.', "
    "'urllib.', 'ftplib.', 'smtplib.', 'ctypes.', 'sqlite3.')\n"
    "    _oe, _te, _de = frozenset(('os.remove', 'os.unlink', 'os.rmdir', "
    "'os.mkdir', 'os.chmod', 'os.chown', 'os.truncate', 'os.utime', "
    "'shutil.rmtree')), frozenset(('os.rename', 'os.replace', 'os.link', "
    "'os.symlink')), frozenset(('os.listdir', 'os.scandir'))\n"
    "    _wf = getattr(os, 'O_WRONLY', 1) | getattr(os, 'O_RDWR', 2) "
    "| getattr(os, 'O_CREAT', 64) | getattr(os, 'O_TRUNC', 512) "
    "| getattr(os, 'O_APPEND', 1024)\n"
    "    _dn = frozenset((os.devnull.replace('/', _sep).lower(), '\\\\\\\\.\\\\nul', 'nul'))\n"
    "    if os.name == 'nt':\n"
    "        import nt as _nt\n"
    "        _gfp, _gfn = _nt._getfullpathname, _nt._getfinalpathname\n"
    "        if _gfn is None or _gfp is os.path.abspath: "
    "raise RuntimeError('NK_PROVER_SANDBOX_NT_MISSING')\n"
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
    "    def _h(ev, args, _be=_be, _bp=_bp, _oe=_oe, _te=_te, _de=_de, "
    "_sb=_sb, _rr=_rr, _dn=_dn, _wf=_wf, _sep=_sep, _ty=type, _st=str, "
    "_by=bytes, _in=int, _an=any, _ln=len, _bl=bool, _PE=PermissionError, "
    "_sw=str.startswith, _bsw=bytes.startswith, _lo=str.lower, "
    "_rep=str.replace, _rst=str.rstrip, _bd=bytes.decode, _cwd=os.getcwd, "
    "_gfp=_gfp, _gfn=_gfn, _ra=_res_anc, _stx=_stx, _fsp=os.fspath):\n"
    "        if ev in _be or _sw(ev, _bp): "
    "raise _PE(f'NK_PROVER_SANDBOX_BLOCKED:{ev}').with_traceback(None)\n"
    "        if ev in ('os.putenv', 'os.unsetenv'):\n"
    "            if not args or not ((_ty(args[0]) is _st "
    "and _sw(args[0], 'PYTEST_')) or (_ty(args[0]) is _by "
    "and _bsw(args[0], b'PYTEST_'))): "
    "raise _PE(f'NK_PROVER_SANDBOX_BLOCKED:{ev}').with_traceback(None)\n"
    "            return\n"
    "        if ev == 'os.chdir':\n"
    "            if not args: "
    "raise _PE('NK_PROVER_SANDBOX_FS_BLOCKED:os.chdir').with_traceback(None)\n"
    "            _tgt, _mode, _tag = (args[0],), 1, 'NK_PROVER_SANDBOX_FS_BLOCKED:os.chdir'\n"
    "        elif ev in _oe or ev in _te:\n"
    "            if _ln(args) < (1 if ev in _oe else 2): "
    "raise _PE(f'NK_PROVER_SANDBOX_FS_BLOCKED:{ev}').with_traceback(None)\n"
    "            _tgt, _mode, _tag = ((args[0],) if ev in _oe else "
    "(args[0], args[1])), 1, f'NK_PROVER_SANDBOX_FS_BLOCKED:{ev}'\n"
    "        elif ev in _de:\n"
    "            _tgt, _mode, _tag = (args[0] if args and args[0] is not None "
    "else _cwd(),), 0, f'NK_PROVER_SANDBOX_DIR_BLOCKED:{ev}'\n"
    "        elif ev == 'open' and args:\n"
    "            if (_ln(args) >= 2 and args[1] is not None "
    "and _ty(args[1]) is not _st) or (_ln(args) >= 3 and args[2] is not None "
    "and _ty(args[2]) is not _in): "
    "raise _PE('NK_PROVER_SANDBOX_MODE_BLOCKED').with_traceback(None)\n"
    "            _iw = (_ln(args) >= 2 and _ty(args[1]) is _st "
    "and _an(c in args[1] for c in 'wax+')) or (_ln(args) >= 3 "
    "and _ty(args[2]) is _in and _bl(args[2] & _wf))\n"
    "            if _ty(args[0]) is _in:\n"
    "                if args[0] not in (0, 1, 2) or (_iw and args[0] == 0): "
    "raise _PE('NK_PROVER_SANDBOX_FD_BLOCKED').with_traceback(None)\n"
    "                return\n"
    "            _tgt, _mode, _tag = (args[0],), (2 if _iw else 3), "
    "('NK_PROVER_SANDBOX_WRITE_BLOCKED' if _iw else 'NK_PROVER_SANDBOX_READ_BLOCKED')\n"
    "        else: return\n"
    "        for _rw in _tgt:\n"
    "            if _rw is None or _ty(_rw) is _in: raise _PE(_tag).with_traceback(None)\n"
    "            _rs = _rw if _ty(_rw) is _st else ("
    "_bd(_rw, 'utf-8', 'surrogateescape') if _ty(_rw) is _by else _fsp(_rw))\n"
    "            if _ty(_rs) is _by: _rs = _bd(_rs, 'utf-8', 'surrogateescape')\n"
    "            if _ty(_rs) is not _st: raise _PE(_tag).with_traceback(None)\n"
    "            if _mode >= 2 and _lo(_rep(_rs, '/', _sep)) in _dn: continue\n"
    "            _fp = _ra(_rs) if _gfn is not None else ''\n"
    "            if not _fp:\n"
    "                if _mode in (1, 2) and _gfn is not None: "
    "raise _PE(_tag).with_traceback(None)\n"
    "                _fp = _gfp(_rs)\n"
    "            _fp = _rst(_lo(_rep(_stx(_fp), '/', _sep)), _sep)\n"
    "            _ok = (_fp == _sb or _sw(_fp, _sb + _sep)) if _mode in (1, 2) "
    "else _an(_fp == _r or _sw(_fp, _r + _sep) for _r in _rr)\n"
    "            if not _ok: raise _PE(_tag).with_traceback(None)\n"
    "    sys.addaudithook(_h)\n"
    "    return _sp, _usp\n"
    "_sp, _usp = _install(); del _install\n"
    "os.environ['PYTEST_DISABLE_PLUGIN_AUTOLOAD'] = '1'\n"
    "for _p in dict.fromkeys([*_sp, *([_usp] if _usp else [])]):\n"
    "    if _p not in sys.path: sys.path.append(_p)\n"
    "import pytest\n"
    "if len(sys.argv) > 3 and sys.argv[3] and os.path.isdir(sys.argv[3]): "
    "sys.path.insert(0, sys.argv[3])\n"
    "_root = pathlib.Path(__file__).resolve().parent\n"
    "raise SystemExit(pytest.main(['-q', '--no-header', '--noconftest', '-p', "
    "'no:cacheprovider', f'--rootdir={_root}', f'-c={_root / \"pytest.ini\"}', "
    "f'--basetemp={sys.argv[2]}', sys.argv[1]]))\n"
)
_MAX_OUTPUT_TAIL_CHARS, _DEFAULT_TIMEOUT_SEC, _MIN_TIMEOUT_SEC, _MAX_TIMEOUT_SEC = (
    2000,
    15.0,
    1.0,
    60.0,
)
_STATUS_KEYS = ("CONFIRMED_EXEC", "NOT_REPRODUCED", "PROVER_ERROR")

__all__ = (
    "_ALLOWED_SAFE_IMPORTS",
    "_BLOCKED_SYMBOLS",
    "_BLOCKED_WS_NAMES",
    "_DEFAULT_TIMEOUT_SEC",
    "_HARD_REPRO_ERRS",
    "_MAX_OUTPUT_TAIL_CHARS",
    "_MAX_TIMEOUT_SEC",
    "_MIN_TIMEOUT_SEC",
    "_SANDBOX_BOOTSTRAP",
    "_SECRET_FILE_EXTS",
    "_SECRET_FILE_NAMES",
    "_SKIP_COPY_DIRS",
    "_SOFT_REPRO_ERRS",
    "_STATUS_KEYS",
)
