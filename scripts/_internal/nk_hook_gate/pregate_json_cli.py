"""Parser CLI e JSON pure-stdlib a zero import per il pre-gate veloce di nk_hook_gate."""

from __future__ import annotations

import os
import sys

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, Dict, Optional, Sequence

_VALID_SUBCOMMANDS = frozenset(("probe", "session-start", "write-gate", "fasttrack", "integrity", "stop-evidence"))
_BOOL_FLAGS = {
    "--shadow": "shadow", "--enforce-stop": "enforce_stop", "--native-contract": "native_contract",
    "--strict-external": "strict_external", "--init": "init", "--check": "check",
}
_VAL_FLAGS = {
    "--event": "event", "--conversation-id": "conversation_id", "--project-root": "project_root",
    "--target": "target", "--command": "command", "--content": "content",
}
_JSON_WS = " \t\r\n"
_FAST_JSON_LITS = {"t": ("true", True), "f": ("false", False), "n": ("null", None)}
_FAST_JSON_ERR = object()


class _HookCliArgs:
    """Contenitore leggero per argomenti CLI senza importare types o argparse."""

    def __init__(self) -> None:
        self.subcommand = "probe"
        self.event = "Unknown"
        self.conversation_id: Optional[str] = None
        self.project_root: Optional[str] = None
        self.shadow = False
        self.enforce_stop = False
        self.native_contract = False
        self.strict_external = False
        self.target = ""
        self.command = ""
        self.content = ""
        self.init = False
        self.check = False


def _argparse_fallback_help(argv: Optional[Sequence[str]]) -> Any:
    """Carica argparse solo per -h/--help o errori CLI preservando l'output standard."""
    import argparse

    parser = argparse.ArgumentParser(description="NK Hub Generation Fast Stdlib Hook Gate V2")
    parser.add_argument("subcommand", nargs="?", default="probe", choices=("probe", "session-start", "write-gate", "fasttrack", "stop-evidence", "integrity"))
    parser.add_argument("--event", type=str, default="Unknown")
    parser.add_argument("--conversation-id", type=str, default=None)
    parser.add_argument("--project-root", type=str, default=None)
    parser.add_argument("--target", type=str, default="")
    parser.add_argument("--command", type=str, default="")
    parser.add_argument("--content", type=str, default="")
    parser.add_argument("--init", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--strict-external", action="store_true")
    parser.add_argument("--native-contract", action="store_true")
    parser.add_argument("--shadow", action="store_true")
    parser.add_argument("--enforce-stop", action="store_true")
    return parser.parse_args(argv)


def _parse_hook_cli_args(argv: Optional[Sequence[str]]) -> Any:
    """Analizza gli argomenti CLI senza importare argparse nei percorsi caldi su Python 3.14."""
    tokens = list(sys.argv[1:] if argv is None else argv)
    if "-h" in tokens or "--help" in tokens:
        return _argparse_fallback_help(tokens)
    parsed = _HookCliArgs()
    seen_pos, i, n = False, 0, len(tokens)
    while 0 <= i < n:
        tok = tokens[i]
        if tok in _BOOL_FLAGS:
            setattr(parsed, _BOOL_FLAGS[tok], True)
            i += 1
            continue
        key, eq, val = tok.partition("=")
        if (attr := _VAL_FLAGS.get(key)) is not None:
            if eq:
                setattr(parsed, attr, val)
                i += 1
            elif i + 1 < n:
                setattr(parsed, attr, tokens[i + 1])
                i += 2
            else:
                return _argparse_fallback_help(tokens)
            continue
        if not seen_pos and tok in _VALID_SUBCOMMANDS:
            parsed.subcommand, seen_pos = tok, True
            i += 1
            continue
        return _argparse_fallback_help(tokens)
    return parsed


def _pregate_restore_stdin(raw_stdin: str) -> None:
    """Ripristina sys.stdin per il fallback sul percorso lento."""
    import io

    sys.stdin = io.StringIO(raw_stdin)


def _pregate_read_stdin_raw() -> Optional[str]:
    """Legge stdin grezzo una sola volta senza fallire su pipe Windows."""
    try:
        buf = getattr(sys.stdin, "buffer", None)
        if buf is not None:
            raw_b = buf.read()
            return raw_b.decode("utf-8", errors="replace") if isinstance(raw_b, (bytes, bytearray)) else str(raw_b or "")
        return sys.stdin.read()
    except OSError:
        return None


def _fast_json_skip_ws(s: str, i: int, n: int) -> int:
    while 0 <= i < n and s[i] in _JSON_WS:
        i += 1
    return i


def _fast_json_parse_obj(s: str, i: int, n: int, scan_fn: Any) -> tuple[dict[str, Any], int]:
    obj: dict[str, Any] = {}
    i = _fast_json_skip_ws(s, i + 1, n)
    if i < n and s[i] == "}":
        return obj, i + 1
    while 0 <= i < n:
        if s[i] != '"':
            raise ValueError("expected key")
        key, i = scan_fn(s, i + 1, True)
        i = _fast_json_skip_ws(s, i, n)
        if i >= n or s[i] != ":":
            raise ValueError("expected :")
        val, i = _fast_json_parse_val(s, _fast_json_skip_ws(s, i + 1, n), n, scan_fn)
        obj[key] = val
        i = _fast_json_skip_ws(s, i, n)
        if i < n and s[i] == ",":
            i = _fast_json_skip_ws(s, i + 1, n)
            continue
        if i < n and s[i] == "}":
            return obj, i + 1
        raise ValueError("expected , or }")
    raise ValueError("unterminated object")


def _fast_json_parse_arr(s: str, i: int, n: int, scan_fn: Any) -> tuple[list[Any], int]:
    arr: list[Any] = []
    i = _fast_json_skip_ws(s, i + 1, n)
    if i < n and s[i] == "]":
        return arr, i + 1
    while 0 <= i < n:
        val, i = _fast_json_parse_val(s, i, n, scan_fn)
        arr.append(val)
        i = _fast_json_skip_ws(s, i, n)
        if i < n and s[i] == ",":
            i = _fast_json_skip_ws(s, i + 1, n)
            continue
        if i < n and s[i] == "]":
            return arr, i + 1
        raise ValueError("expected , or ]")
    raise ValueError("unterminated array")


def _fast_json_parse_num(s: str, i: int, n: int) -> tuple[Any, int]:
    j = i + 1
    while 0 <= j < n and s[j] in "0123456789.eE+-":
        j += 1
    num_s = s[i:j]
    return (float(num_s) if ("." in num_s or "e" in num_s or "E" in num_s) else int(num_s)), j


def _fast_json_parse_val(s: str, i: int, n: int, scan_fn: Any) -> tuple[Any, int]:
    if i >= n:
        raise ValueError("unexpected eof")
    ch = s[i]
    if ch == '"':
        return scan_fn(s, i + 1, True)
    if ch == "{":
        return _fast_json_parse_obj(s, i, n, scan_fn)
    if ch == "[":
        return _fast_json_parse_arr(s, i, n, scan_fn)
    if ch in _FAST_JSON_LITS:
        lit, val = _FAST_JSON_LITS[ch]
        if s.startswith(lit, i):
            return val, i + len(lit)
    if ch == "-" or ("0" <= ch <= "9"):
        return _fast_json_parse_num(s, i, n)
    raise ValueError("invalid json")


def _try_fast_json_dict(cleaned: str) -> Any:
    try:
        import _json

        val, end_i = _fast_json_parse_val(cleaned, 0, len(cleaned), _json.scanstring)
        if end_i == len(cleaned):
            return val if isinstance(val, dict) else None
    except (ValueError, IndexError, TypeError):
        return _FAST_JSON_ERR
    return _FAST_JSON_ERR


def _pregate_parse_payload(raw_stdin: str) -> Optional[Dict[str, Any]]:
    """Decodifica il payload JSON su dict evitando il caricamento di json sul percorso veloce."""
    cleaned = raw_stdin.lstrip("\ufeff").strip()
    if not cleaned:
        return None
    if cleaned == "{}":
        return {}
    fast_res = _try_fast_json_dict(cleaned)
    if fast_res is not _FAST_JSON_ERR:
        return fast_res
    try:
        import json

        payload = json.loads(cleaned)
        return payload if isinstance(payload, dict) else None
    except (ValueError, TypeError):
        return None


def _resolve_prod_scripts_dir() -> str:
    """Risolve la directory scripts di produzione partendo dal percorso reale del modulo."""
    script_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    parent_dir = os.path.dirname(script_dir)
    grand_dir = os.path.dirname(parent_dir)
    great_dir = os.path.dirname(grand_dir)
    if os.path.basename(parent_dir) == ".staging":
        return os.path.join(grand_dir, "scripts")
    if os.path.basename(grand_dir) == "lanes" and os.path.basename(great_dir) == ".staging":
        return os.path.join(os.path.dirname(great_dir), "scripts")
    return script_dir
