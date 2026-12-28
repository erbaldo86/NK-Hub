# [ROLE]: Pure-stdlib inline stdin, strict JSON, Win32 LocalAppData, and path-key primitives.
"""Primitive pure-stdlib (-I -S -B) per stdin pipe, JSON strict, LocalAppData e path inline."""

from __future__ import annotations

import errno
import math
import os
import stat
import sys

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, Dict, Optional, Tuple

CID_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
PATH_CANONICAL_NAMES = frozenset(
    {
        "targetfile",
        "path",
        "absolutepath",
        "filepath",
        "notebookpath",
        "file",
        "target",
        "searchpath",
        "searchdirectory",
        "directorypath",
    }
)
STG_PATH_CANONICAL_NAMES = frozenset(
    {
        "targetfile",
        "path",
        "absolutepath",
        "filepath",
        "notebookpath",
        "file",
        "target",
    }
)
CMD_CHECK_KEYS = (
    "CommandLine",
    "command_line",
    "command",
    "cmd",
    "Content",
    "content",
    "CodeContent",
    "code_content",
    "Replacement",
    "replacement",
    "ReplacementContent",
    "replacement_content",
    "ReplacementChunks",
    "replacement_chunks",
    "new_string",
    "new_str",
    "ServerName",
    "server_name",
    "serverName",
    "ToolName",
    "mcp_tool_name",
    "mcpToolName",
)


def inline_is_reparse(path_str: str) -> bool:
    """True se path_str e symlink/junction o produce errore diverso da ENOENT."""
    try:
        st = os.lstat(path_str)
        return stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x0400) != 0
    except OSError as exc:
        return getattr(exc, "errno", None) != errno.ENOENT


def is_valid_inline_cid(raw: Any) -> bool:
    """Valida che raw sia un conversation_id ASCII alfanumerico/underscore/dash di 1..64 char."""
    return isinstance(raw, str) and 1 <= len(raw) <= 64 and all(ch in CID_CHARS for ch in raw)


def inline_env_cid() -> Optional[str]:
    """Legge il conversation_id dalle variabili ambiente NK/Antigravity."""
    return os.environ.get("NK_CONVERSATION_ID") or os.environ.get("ANTIGRAVITY_CONVERSATION_ID")


def win32_pipe_empty(fd: int, deadline_ms: float = 50.0) -> bool:
    """Verifica non-bloccante su Win32 se una named pipe stdin risulta vuota entro deadline_ms."""
    if sys.platform != "win32":
        return False
    try:
        import _winapi
        import msvcrt
        import time

        handle = msvcrt.get_osfhandle(fd)
        avail, _ = _winapi.PeekNamedPipe(handle, 0)
        if avail > 0:
            return False
        deadline = time.monotonic() + (max(1.0, float(deadline_ms)) / 1000.0)
        while time.monotonic() < deadline:
            time.sleep(0.002)
            avail, _ = _winapi.PeekNamedPipe(handle, 0)
            if avail > 0:
                return False
        return True
    except (ImportError, OSError):
        return False


def inline_read_stdin_raw() -> Optional[str]:
    """Legge raw stdin gestendo pipe vuote Win32 e decodifica UTF-8 sicura."""
    stream = sys.stdin
    if stream is None:
        return ""
    if sys.platform == "win32" and hasattr(stream, "fileno"):
        try:
            fd = stream.fileno()
            if (os.fstat(fd).st_mode & 0xF000) == 0x1000 and win32_pipe_empty(fd):
                return ""
        except (OSError, ValueError):
            pass
    try:
        if (buf := getattr(stream, "buffer", None)) is not None:
            raw_b = buf.read()
            return (
                raw_b.decode("utf-8", errors="replace")
                if isinstance(raw_b, (bytes, bytearray))
                else str(raw_b or "")
            )
        return stream.read()
    except OSError:
        return None


def inline_restore_stdin(raw_stdin: str) -> None:
    """Ripristina sys.stdin con StringIO(raw_stdin) dopo bail-out dal fast-path inline."""
    import io

    sys.stdin = io.StringIO(raw_stdin)


def inline_abort(raw_stdin: str) -> None:
    """Ripristina stdin e restituisce None per delegare al dispatcher lento."""
    inline_restore_stdin(raw_stdin)
    return None


def json_depth_ok(val: Any, limit: int = 32) -> bool:
    """Verifica iterativamente che la profondita del payload JSON non superi limit."""
    stack: list[tuple[Any, int]] = [(val, 0)]
    while stack:
        cur, depth = stack.pop()
        if depth > limit:
            return False
        if isinstance(cur, dict):
            stack.extend((v, depth + 1) for v in cur.values())
        elif isinstance(cur, list):
            stack.extend((v, depth + 1) for v in cur)
    return True


def inline_no_dup(pairs: list[tuple[str, Any]]) -> Dict[str, Any]:
    """Object-pairs hook che rifiuta chiavi JSON duplicate."""
    out: Dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("dup")
        out[k] = v
    return out


def finite_float(tok: str) -> float:
    """Parse float strict che rifiuta NaN/Infinity."""
    val = float(tok)
    if not math.isfinite(val):
        raise ValueError("non_finite_float")
    return val


def bad_json_const(tok: str) -> Any:
    """Rifiuta costanti JSON non standard (NaN, Infinity, -Infinity)."""
    raise ValueError(tok)


def inline_json_stdlib(cleaned: str) -> Optional[Dict[str, Any]]:
    """Parser JSON strict basato su stdlib json con controlli depth/duplicati/float."""
    import json

    try:
        payload = json.loads(
            cleaned,
            object_pairs_hook=inline_no_dup,
            parse_float=finite_float,
            parse_constant=bad_json_const,
        )
    except (ValueError, TypeError, OverflowError, RecursionError):
        return None
    if not isinstance(payload, dict) or not json_depth_ok(payload, 32):
        return None
    return payload


def inline_json_fast(cleaned: str) -> Optional[Dict[str, Any]]:
    """Parser JSON strict veloce tramite C-extension _json con fallback stdlib."""
    try:
        import _json
    except ImportError:
        return inline_json_stdlib(cleaned)
    ctx = type(
        "_JCtx",
        (),
        {
            "object_hook": None,
            "parse_float": staticmethod(finite_float),
            "parse_int": int,
            "parse_constant": staticmethod(bad_json_const),
            "strict": True,
            "object_pairs_hook": staticmethod(inline_no_dup),
        },
    )()
    try:
        payload, end_i = _json.make_scanner(ctx)(cleaned, 0)
    except Exception:
        return None
    if end_i != len(cleaned) or not isinstance(payload, dict) or not json_depth_ok(payload, 32):
        return None
    return payload


def parse_inline_json_dict(raw_stdin: str) -> Optional[Dict[str, Any]]:
    """Parsa raw_stdin come dict JSON strict; stringa vuota o '{}' restituisce {}."""
    cleaned = raw_stdin.lstrip("\ufeff").strip()
    if not cleaned or cleaned == "{}":
        return {}
    return inline_json_fast(cleaned)


def resolve_win32_localappdata(env: Optional[Dict[str, str]] = None) -> str:
    """Risolve LocalAppData canonico su Win32 (SHGetFolderPathW o override %TEMP% per test)."""
    import tempfile

    eff_env = os.environ if env is None else env
    raw_env = (eff_env.get("LOCALAPPDATA") or "").strip()
    if sys.platform != "win32":
        return raw_env or os.path.expanduser("~/.local/share")
    sh_path = ""
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(260)
        if (
            ctypes.WinDLL("shell32", use_last_error=True).SHGetFolderPathW(
                None, 0x001C, None, 0, buf
            )
            == 0
        ):
            sh_path = buf.value.strip()
    except (ImportError, OSError, AttributeError):
        sh_path = ""
    if raw_env:
        try:
            env_real = os.path.normcase(os.path.realpath(raw_env))
            tmp_roots = [os.path.realpath(tempfile.gettempdir())]
            if sh_path:
                tmp_roots.append(os.path.realpath(os.path.join(sh_path, "Temp")))
            if any(
                env_real.startswith(os.path.normcase(tr).rstrip(os.sep) + os.sep)
                for tr in tmp_roots
            ):
                return raw_env
        except OSError:
            pass
    return sh_path or raw_env or os.path.join(os.path.expanduser("~"), "AppData", "Local")


def is_checked_path_key(
    key: Any, key_tuple: Tuple[str, ...], canonical_set: frozenset[str]
) -> bool:
    """True se key corrisponde a una chiave percorso controllata (esatta o normalizzata)."""
    if not isinstance(key, str):
        return False
    return key in key_tuple or key.strip().lower().replace("_", "") in canonical_set


def validate_checked_path_val(val: Any) -> Tuple[bool, Optional[str]]:
    """Valida un valore percorso rifiutando bool, non-str, NUL o whitespace/dot finali."""
    if val is None or val == "":
        return True, None
    if isinstance(val, bool) or not isinstance(val, str) or "\x00" in val:
        return False, None
    if val != val.strip() or val != val.rstrip(". "):
        return False, None
    return True, val


def inline_extract_checked_paths(
    args: Dict[str, Any],
    key_tuple: Tuple[str, ...],
    *,
    staging_mode: bool = False,
) -> Optional[list[str]]:
    """Estrae i valori percorso validati dal dizionario argomenti del tool."""
    if staging_mode and any(args.get(k) not in (None, "", []) for k in CMD_CHECK_KEYS):
        return None
    canonical_set = STG_PATH_CANONICAL_NAMES if staging_mode else PATH_CANONICAL_NAMES
    found: list[str] = []
    for k, val in args.items():
        if not is_checked_path_key(k, key_tuple, canonical_set):
            continue
        ok, clean_val = validate_checked_path_val(val)
        if not ok:
            return None
        if clean_val is not None:
            found.append(clean_val)
    if staging_mode and len(set(found)) != 1:
        return None
    return found


def inline_read_dict_file(path_str: str) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Legge e parsa un file JSON dict rifiutando symlink/reparse point."""
    if not os.path.lexists(path_str):
        return False, None
    if inline_is_reparse(path_str) or not os.path.isfile(path_str):
        return True, None
    try:
        with open(path_str, "r", encoding="utf-8") as fh:
            return True, parse_inline_json_dict(fh.read())
    except OSError:
        return True, None


_FAST_D4_MARKERS = (
    ".gemini/config",
    "holdout",
    "oracle_lock",
    "governance_lock",
    "tensor_rsi_lock",
    "nk_tracking",
    "commit_train",
    "tensor_sessions",
    "appdata",
    "nk_holdout",
    "nk proget/online",
    "%temp%",
    "%tmp%",
    "%userprofile%",
    "%localappdata%",
    "%appdata%",
    "%home%",
    "%homedrive%",
    "%homepath%",
    "%systemroot%",
    "%windir%",
    "%comspec%",
    "~",
    "$env:",
    "${env:",
    "$home",
    "$(",
    "../",
    "..\\",
    "/..",
    "\\..",
    ".ssh",
    ".aws",
    ".gnupg",
    "id_rsa",
    "id_ed25519",
    "credentials",
    "nk_secret",
    ".key",
    ".pem",
    ".env",
)
_SAFE_GEMINI_D4_DENY = (
    "..",
    ".ssh",
    ".key",
    ".pem",
    ".env",
    "nk_holdout",
    ".gemini/config",
    "credentials",
    "nk_secret",
)
_FAST_EX06_ENV = (
    "NK_HOLDOUT_DIR",
    "NK_COMMIT_TRAIN_DIR",
    "NK_TEST_EX06_ROOT",
    "NK_COMMIT_TRAIN_HMAC_KEY_PATH",
    "NK_SESSION_GRANT_HMAC_KEY_PATH",
    "NK_REPORT_SIGNING_HMAC_KEY_PATH",
    "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH",
    "NK_COMMAND_LEDGER_PATH",
    "NK_JOURNAL_V3_HMAC_KEY_PATH",
    "NK_ROLLBACK_SNAPSHOTS_DIR",
    "NK_TENSOR_RSI_HMAC_KEY_PATH",
    "NK_HOLDOUT_HMAC_KEY_PATH",
    "NK_CANARY_HMAC_SECRET",
    "NK_GOVERNANCE_HMAC_KEY_PATH",
    "NK_NIGHT_MODE",
    "NK_NIGHT_WORKER_ROLE",
)


__all__ = [
    "_FAST_D4_MARKERS",
    "_FAST_EX06_ENV",
    "_SAFE_GEMINI_D4_DENY",
    "CID_CHARS",
    "CMD_CHECK_KEYS",
    "PATH_CANONICAL_NAMES",
    "STG_PATH_CANONICAL_NAMES",
    "bad_json_const",
    "finite_float",
    "inline_abort",
    "inline_env_cid",
    "inline_extract_checked_paths",
    "inline_is_reparse",
    "inline_json_fast",
    "inline_json_stdlib",
    "inline_no_dup",
    "inline_read_dict_file",
    "inline_read_stdin_raw",
    "inline_restore_stdin",
    "is_checked_path_key",
    "is_valid_inline_cid",
    "json_depth_ok",
    "parse_inline_json_dict",
    "resolve_win32_localappdata",
    "validate_checked_path_val",
    "win32_pipe_empty",
]
