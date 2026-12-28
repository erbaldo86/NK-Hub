# [ROLE]: Atomic JSON/stdin I/O, Win32 PeekNamedPipe deadline reader, and stop-evidence IO.
"""
I/O stdin/JSON atomico, PeekNamedPipe deadline 50ms (EX-14), fast-path e helper CLI stop-evidence.
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Tuple

from _internal.nk_common.io import read_json_safe
from _internal.nk_common.paths import get_hooks_temp_dir_common
from _internal.nk_hook_gate import (
    _DELEGATION_TOOLS,
    _IS_WIN,
    _REPARSE_ATTR_MASK,
    _RETRY_WINERRORS,
    _SAFE_READONLY_UNSAFE_ARG_KEYS,
    _STREAK_EXEMPT_TOOLS,
    _WORKSPACE_ROOT,
    _is_safe_conv_id,
)

if TYPE_CHECKING:
    from pathlib import Path
else:
    Path = Any


def _ensure_hooks_subdir(raw_base: str) -> str:
    norm_base = os.path.normpath(raw_base)
    base = (
        norm_base
        if os.path.basename(norm_base).lower() == "nk_hooks"
        else os.path.join(norm_base, "nk_hooks")
    )
    os.makedirs(base, exist_ok=True)
    return base


def _first_env_temp() -> str:
    for key in ("TEMP", "TMP", "TMPDIR"):
        if val := os.environ.get(key, "").strip():
            return val
    return ""


def _get_hooks_temp_dir_str() -> str:
    """Restituisce e crea la directory temporanea hook delegando a nk_common.paths."""
    env_tmp = _first_env_temp()
    if not os.environ.get("NK_HOOKS_TEMP_DIR") and env_tmp:
        return _ensure_hooks_subdir(env_tmp)
    try:
        return _ensure_hooks_subdir(str(get_hooks_temp_dir_common(create=False)))
    except ValueError:
        import tempfile

        return _ensure_hooks_subdir(tempfile.gettempdir())


def _get_hooks_temp_dir() -> Path:
    """Restituisce come oggetto Path la directory temporanea per lo stato degli hook."""
    from pathlib import Path

    return Path(_get_hooks_temp_dir_str())


def _wait_win_pipe_data(handle: int, winapi_mod: Any, deadline_ms: float) -> bool:
    """Attende fino a deadline_ms dati disponibili sulla pipe Win32 senza bloccare."""
    avail, _ = winapi_mod.PeekNamedPipe(handle, 0)
    if avail > 0:
        return False
    deadline = time.monotonic() + (max(1.0, float(deadline_ms)) / 1000.0)
    while time.monotonic() < deadline:
        time.sleep(0.002)
        avail, _ = winapi_mod.PeekNamedPipe(handle, 0)
        if avail > 0:
            return False
    return True


def _is_win_pipe_empty(
    fd: int, deadline_ms: float = 50.0, *, platform_name: Optional[str] = None
) -> bool:
    """Verifica con PeekNamedPipe su finestra deadline >= 50ms (EX-14) se la pipe Win32 e vuota."""
    if (sys.platform if platform_name is None else platform_name) != "win32":
        return False
    import _winapi
    import msvcrt

    try:
        handle = msvcrt.get_osfhandle(fd)
        return _wait_win_pipe_data(handle, _winapi, deadline_ms)
    except OSError:
        return False


_MAX_HOOK_JSON_DEPTH = 32


def _check_json_depth(obj: Any, depth: int = 0) -> None:
    if depth > _MAX_HOOK_JSON_DEPTH:
        raise ValueError("JSON nesting depth exceeded")
    if isinstance(obj, dict):
        for v in obj.values():
            _check_json_depth(v, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            _check_json_depth(v, depth + 1)


def _strict_no_dup_pairs(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _strict_finite_float(raw: str) -> float:
    val = float(raw)
    if not math.isfinite(val):
        raise ValueError("Non-finite float literal rejected")
    return val


def _strict_bad_constant(tok: str) -> Any:
    raise ValueError(f"Invalid JSON constant: {tok!r}")


def _loads_strict_hook_json(cleaned: str) -> Any:
    """Decodifica JSON strict per hook rifiutando chiavi duplicate, NaN/Inf e depth > 32."""
    parsed = json.loads(
        cleaned,
        object_pairs_hook=_strict_no_dup_pairs,
        parse_float=_strict_finite_float,
        parse_constant=_strict_bad_constant,
    )
    _check_json_depth(parsed)
    return parsed


def _is_stdin_stream_idle(stream: Any) -> bool:
    """True se lo stream stdin e un TTY o una pipe Win32 vuota oltre la finestra EX-14."""
    try:
        is_tty = bool(stream.isatty())
    except (AttributeError, OSError, ValueError):
        is_tty = False
    if is_tty:
        return True
    if not (_IS_WIN and hasattr(stream, "fileno")):
        return False
    try:
        fd = stream.fileno()
        return (os.fstat(fd).st_mode & 0xF000) == 0x1000 and _is_win_pipe_empty(fd)
    except (AttributeError, OSError, ValueError, TypeError):
        return False


def _read_raw_from_stream(stream: Any) -> Optional[str]:
    """
    Legge il testo grezzo da stream via buffer UTF-8 con fallback text read; None se vuoto/OSError.
    """
    if stream is None or _is_stdin_stream_idle(stream):
        return None
    buf = getattr(stream, "buffer", None)
    try:
        if buf is None:
            return stream.read()
        raw_b = buf.read()
        return (
            raw_b.decode("utf-8", errors="replace")
            if isinstance(raw_b, (bytes, bytearray))
            else str(raw_b or "")
        )
    except OSError:
        return None


def _parse_strict_payload_str(raw: str) -> Tuple[Dict[str, Any], bool]:
    """Decodifica un payload JSON strict da stringa restituendo (payload_dict, parse_error)."""
    cleaned = raw.lstrip("\ufeff").strip() if raw else ""
    if not cleaned:
        return {}, False
    try:
        parsed = _loads_strict_hook_json(cleaned)
    except Exception:
        return {}, True
    return (parsed, False) if isinstance(parsed, dict) else ({}, True)


def _read_stdin_payload_ex(
    *, stdin_text: Optional[str] = None, stdin_stream: Any = None
) -> Tuple[Dict[str, Any], bool]:
    """
    Legge JSON da stdin via buffer UTF-8 con fallback StringIO restituendo (payload, parse_error).
    """
    try:
        if stdin_text is not None:
            raw: Optional[str] = stdin_text
        else:
            stream = stdin_stream if stdin_stream is not None else sys.stdin
            raw = _read_raw_from_stream(stream)
        if raw is None:
            return {}, False
        return _parse_strict_payload_str(raw)
    except Exception:
        return {}, True


def _resolve_conv_id(
    cli_id: Optional[str], payload: Dict[str, Any], *, env: Optional[Mapping[str, str]] = None
) -> str:
    """Risolve l'identificativo di conversazione validato o fallback SHA-256."""
    eff_env = env if env is not None else os.environ
    for raw in (
        cli_id,
        payload.get("conversationId"),
        payload.get("conversation_id"),
        eff_env.get("NK_CONVERSATION_ID"),
        eff_env.get("ANTIGRAVITY_CONVERSATION_ID"),
    ):
        if _is_safe_conv_id(raw):
            return str(raw)
    import hashlib

    norm_ws = os.path.realpath(str(_WORKSPACE_ROOT)).lower().encode("utf-8")
    return f"default_{hashlib.sha256(norm_ws).hexdigest()[:10]}"


def _is_path_reparse_str(path_str: str) -> bool:
    """Rileva symlink o Win32 junction/reparse point senza istanziare pathlib."""
    try:
        if os.path.islink(path_str):
            return True
        st = os.lstat(path_str)
        return (getattr(st, "st_file_attributes", 0) & _REPARSE_ATTR_MASK) != 0
    except OSError:
        return False


def _is_path_reparse_point(path_obj: Path | str) -> bool:
    """Rileva symlink o Win32 junction/reparse point sul percorso indicato."""
    return _is_path_reparse_str(str(path_obj))


def _read_json_safe(path_obj: Path | str) -> Optional[Dict[str, Any]]:
    """Legge un JSON locale rifiutando symlink o reparse point su path e parent."""
    return read_json_safe(path_obj, require_dict=True, reparse_check=_is_path_reparse_point)


def _write_temp_exclusive(tmp_str: str, raw: bytes) -> None:
    """Crea e scrive un file temporaneo esclusivo (O_EXCL, 0o600)."""
    fd = os.open(tmp_str, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, raw)
    finally:
        os.close(fd)


def _replace_with_win_retry(tmp_str: str, path_str: str) -> None:
    """Esegue os.replace(tmp_str, path_str) con controllo reparse e backoff su errori Win32."""
    for attempt, delay in enumerate((0.01, 0.02, 0.04, 0.08, 0.16, 0.32)):
        try:
            if os.path.exists(path_str) and _is_path_reparse_str(path_str):
                return
            os.replace(tmp_str, path_str)
            return
        except OSError as exc:
            if getattr(exc, "winerror", None) not in _RETRY_WINERRORS or attempt >= 5:
                return
            time.sleep(delay)


def _cleanup_temp_safe(tmp_str: str) -> None:
    """Rimuove il file temporaneo residuo se presente e non reparse."""
    try:
        if os.path.exists(tmp_str) and not _is_path_reparse_str(tmp_str):
            os.unlink(tmp_str)
    except OSError:
        return


def _write_json_atomic_str(path_str: str, data: Dict[str, Any]) -> None:
    """Scrive atomicamente un JSON in %TEMP%/nk_hooks con protezione symlink e retry Win32."""
    parent_dir = os.path.dirname(path_str)
    if parent_dir and _is_path_reparse_str(parent_dir):
        return
    if os.path.exists(path_str) and _is_path_reparse_str(path_str):
        return
    tmp_str = f"{path_str}.{os.getpid()}.{time.time_ns()}.tmp"
    if os.path.exists(tmp_str) and _is_path_reparse_str(tmp_str):
        return
    raw = json.dumps(data, ensure_ascii=True).encode("utf-8")
    try:
        _write_temp_exclusive(tmp_str, raw)
        _replace_with_win_retry(tmp_str, path_str)
    except (OSError, ValueError, TypeError):
        return
    finally:
        _cleanup_temp_safe(tmp_str)


def _write_json_atomic_safe(path_obj: Path, data: Dict[str, Any]) -> None:
    """Scrive atomicamente un JSON da Path rifiutando symlink o reparse point."""
    _write_json_atomic_str(str(path_obj), data)


def _sha256_file(path: Path) -> str:
    """Calcola l'hash SHA-256 del file indicato normalizzando i fine riga."""
    import hashlib

    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _extract_first_section(text: str) -> str:
    """Estrae la prima sezione storica da PATCH_NOTES.md per il controllo prepend-only."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for idx, ln in enumerate(lines):
        if ln.startswith("## "):
            return "\n".join(lines[idx : idx + 6])
    return "\n".join(lines[:6])


def _extract_historical_headers(text: str) -> List[str]:
    """Estrae tutte le intestazioni storiche di livello ## da PATCH_NOTES.md."""
    return [ln.strip() for ln in text.splitlines() if ln.strip().startswith("## ")]


def _extract_tool_identity(payload: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
    """Estrae (tool_call, tool_name) dal payload supportando camelCase e snake_case."""
    tc = (
        payload.get("toolCall")
        if isinstance(payload.get("toolCall"), dict)
        else (payload.get("tool_call") if isinstance(payload.get("tool_call"), dict) else {})
    )
    tname = str(
        payload.get("toolName")
        or payload.get("tool_name")
        or payload.get("name")
        or tc.get("name")
        or tc.get("toolName")
        or tc.get("tool_name")
        or ""
    ).strip()
    return tc, tname


def _extract_args_dict(payload: Dict[str, Any], tool_call: Dict[str, Any]) -> Dict[str, Any]:
    """Estrae il dizionario argomenti supportando sia chiavi camelCase sia snake_case."""
    for cand in (
        payload.get("args"),
        payload.get("arguments"),
        payload.get("tool_input"),
        payload.get("toolInput"),
        payload.get("input"),
        tool_call.get("args"),
        tool_call.get("arguments"),
        tool_call.get("tool_input"),
        tool_call.get("toolInput"),
        tool_call.get("input"),
    ):
        if isinstance(cand, dict):
            return cand
        if isinstance(cand, str) and cand.strip().startswith("{"):
            try:
                parsed_c = json.loads(cand)
            except (json.JSONDecodeError, ValueError, TypeError):
                continue
            if isinstance(parsed_c, dict):
                return parsed_c
    return payload if isinstance(payload, dict) else {}


def _has_unsafe_readonly_args(args: Dict[str, Any]) -> bool:
    """
    Verifica che gli argomenti di un tool read-only non contengano chiavi shell/scrittura/MCP o byte
    nulli.
    """
    if not isinstance(args, dict):
        return True
    for k in _SAFE_READONLY_UNSAFE_ARG_KEYS:
        val = args.get(k)
        if isinstance(val, str):
            if val.strip():
                return True
        elif isinstance(val, list):
            if val:
                return True
        elif val is not None:
            return True
    return any(isinstance(v, str) and "\x00" in v for v in args.values())


def _write_probe_record(conv_id: str, event: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Registra in modo leggero e veloce evento e chiavi payload nella sonda jsonl."""
    probe_file = os.path.join(_get_hooks_temp_dir_str(), f"probe_{conv_id}.jsonl")
    _, tool_name = _extract_tool_identity(payload)
    record = {
        "timestamp": time.time(),
        "event": event,
        "conversation_id": conv_id,
        "payload_keys": sorted(payload.keys()),
        "tool_name": tool_name,
    }
    with open(probe_file, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(record, ensure_ascii=True) + "\n")
    return {}


def _read_fasttrack_streak(conv_id: str) -> int:
    """Legge lo streak fasttrack corrente con sola libreria os/json senza reparse escape."""
    data = _read_json_safe(os.path.join(_get_hooks_temp_dir_str(), f"fasttrack_{conv_id}.json"))
    if data is None:
        return 0
    try:
        return int(data.get("streak", 0))
    except Exception:
        return 0


def _update_fasttrack_streak(conv_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Aggiorna atomicamente lo streak fasttrack evitando scritture parziali."""
    ft_file = os.path.join(_get_hooks_temp_dir_str(), f"fasttrack_{conv_id}.json")
    data = _read_json_safe(ft_file)
    state: Dict[str, Any] = dict(data) if data is not None else {"streak": 0}
    _, tname = _extract_tool_identity(payload)
    tname_low = tname.lower()
    if tname_low in _DELEGATION_TOOLS or payload.get("reset") is True:
        state["streak"] = 0
    elif tname_low in _STREAK_EXEMPT_TOOLS or not tname_low:
        try:
            state["streak"] = int(state.get("streak", 0))
        except Exception:
            state["streak"] = 0
    else:
        try:
            state["streak"] = int(state.get("streak", 0)) + 1
        except Exception:
            state["streak"] = 1
    _write_json_atomic_str(ft_file, state)
    if state["streak"] > 32:
        return {
            "streak": state["streak"],
            "ephemeralMessage": (
                f"[RULE-01] Fast-Track streak ({state['streak']} > 32). "
                "Delegate work via invoke_subagent."
            ),
        }
    return {}


def _log_shadow_decision(conv_id: str, subcommand: str, event: str, res: Dict[str, Any]) -> None:
    """Registra in modalita shadow i potenziali blocchi o avvisi nel file shadow jsonl."""
    shadow_file = os.path.join(_get_hooks_temp_dir_str(), f"shadow_{conv_id}.jsonl")
    decision_val = res.get("decision") or ("warn" if res.get("ephemeralMessage") else "allow")
    record = {
        "timestamp": time.time(),
        "subcommand": subcommand,
        "event": event,
        "conversation_id": conv_id,
        "would_decide": decision_val,
        "decision": decision_val,
        "reason": res.get("reason") or res.get("ephemeralMessage") or "",
    }
    with open(shadow_file, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(record, ensure_ascii=True) + "\n")


__all__: list[str] = []
