"""I/O stdin/JSON atomico, PeekNamedPipe deadline 50ms (EX-14), fast-path e helper CLI stop-evidence."""

from __future__ import annotations

import json
import math
import os
import sys
import time
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Tuple

from _internal.nk_common.host_adapter import extract_termination_reason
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

_MAX_STOP_RETRIES = 1
_MAX_QUEUE_STALLS = 2
_Z3_FALLBACK_TOKENS, _Z3_FALLBACK_STEPS = 480_000, 250
_VEL_FALLBACK_DELTA, _VEL_FALLBACK_CUR, _VEL_FALLBACK_STEPS = 60_000, 375_000, 185


def _ensure_hooks_subdir(raw_base: str) -> str:
    norm_base = os.path.normpath(raw_base)
    base = norm_base if os.path.basename(norm_base).lower() == "nk_hooks" else os.path.join(norm_base, "nk_hooks")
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


def _is_win_pipe_empty(fd: int, deadline_ms: float = 50.0, *, platform_name: Optional[str] = None) -> bool:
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


def _read_stdin_payload_ex(*, stdin_text: Optional[str] = None, stdin_stream: Any = None) -> Tuple[Dict[str, Any], bool]:
    """Legge JSON da stdin via buffer UTF-8 con fallback StringIO restituendo (payload, parse_error)."""
    try:
        if stdin_text is not None:
            raw = stdin_text
        else:
            stream = stdin_stream if stdin_stream is not None else sys.stdin
            if stream is None:
                return {}, False
            try:
                if stream.isatty():
                    return {}, False
            except Exception:
                pass
            if _IS_WIN and hasattr(stream, "fileno"):
                try:
                    fd = stream.fileno()
                    if (os.fstat(fd).st_mode & 0xF000) == 0x1000 and _is_win_pipe_empty(fd):
                        return {}, False
                except Exception:
                    pass
            buf = getattr(stream, "buffer", None)
            try:
                if buf is not None:
                    raw_b = buf.read()
                    raw = raw_b.decode("utf-8", errors="replace") if isinstance(raw_b, (bytes, bytearray)) else str(raw_b or "")
                else:
                    raw = stream.read()
            except OSError:
                return {}, False
        cleaned = raw.lstrip("\ufeff").strip() if raw else ""
        if not cleaned:
            return {}, False
        try:
            parsed = _loads_strict_hook_json(cleaned)
        except Exception:
            return {}, True
        return (parsed, False) if isinstance(parsed, dict) else ({}, True)
    except Exception:
        return {}, True


def _resolve_conv_id(cli_id: Optional[str], payload: Dict[str, Any], *, env: Optional[Mapping[str, str]] = None) -> str:
    """Risolve l'identificativo di conversazione validato o fallback SHA-256."""
    eff_env = env if env is not None else os.environ
    for raw in (cli_id, payload.get("conversationId"), payload.get("conversation_id"), eff_env.get("NK_CONVERSATION_ID"), eff_env.get("ANTIGRAVITY_CONVERSATION_ID")):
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
        if (getattr(st, "st_file_attributes", 0) & _REPARSE_ATTR_MASK) != 0:
            return True
    except OSError:
        pass
    return False


def _is_path_reparse_point(path_obj: Path | str) -> bool:
    """Rileva symlink o Win32 junction/reparse point sul percorso indicato."""
    return _is_path_reparse_str(str(path_obj))


def _read_json_safe(path_obj: Path | str) -> Optional[Dict[str, Any]]:
    """Legge un JSON locale rifiutando symlink o reparse point su path e parent."""
    return read_json_safe(path_obj, require_dict=True, reparse_check=_is_path_reparse_point)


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
        fd = os.open(tmp_str, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, raw)
        finally:
            os.close(fd)
        for attempt, delay in enumerate((0.01, 0.02, 0.04, 0.08, 0.16, 0.32)):
            try:
                if os.path.exists(path_str) and _is_path_reparse_str(path_str):
                    return
                os.replace(tmp_str, path_str)
                return
            except OSError as exc:
                if getattr(exc, "winerror", None) in _RETRY_WINERRORS and attempt < 5:
                    time.sleep(delay)
                    continue
                return
    except Exception:
        pass
    finally:
        try:
            if os.path.exists(tmp_str) and not _is_path_reparse_str(tmp_str):
                os.unlink(tmp_str)
        except OSError:
            pass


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
    tc = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else (payload.get("tool_call") if isinstance(payload.get("tool_call"), dict) else {})
    tname = str(
        payload.get("toolName") or payload.get("tool_name") or payload.get("name")
        or tc.get("name") or tc.get("toolName") or tc.get("tool_name") or ""
    ).strip()
    return tc, tname


def _extract_args_dict(payload: Dict[str, Any], tool_call: Dict[str, Any]) -> Dict[str, Any]:
    """Estrae il dizionario argomenti supportando sia chiavi camelCase sia snake_case."""
    for cand in (
        payload.get("args"), payload.get("arguments"), payload.get("tool_input"), payload.get("toolInput"), payload.get("input"),
        tool_call.get("args"), tool_call.get("arguments"), tool_call.get("tool_input"), tool_call.get("toolInput"), tool_call.get("input"),
    ):
        if isinstance(cand, dict):
            return cand
        if isinstance(cand, str) and cand.strip().startswith("{"):
            try:
                parsed_c = json.loads(cand)
                if isinstance(parsed_c, dict):
                    return parsed_c
            except Exception:
                pass
    return payload if isinstance(payload, dict) else {}


def _has_unsafe_readonly_args(args: Dict[str, Any]) -> bool:
    """Verifica che gli argomenti di un tool read-only non contengano chiavi shell/scrittura/MCP o byte nulli."""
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
    record = {"timestamp": time.time(), "event": event, "conversation_id": conv_id, "payload_keys": sorted(payload.keys()), "tool_name": tool_name}
    with open(probe_file, "a", encoding="utf-8") as fh:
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
        return {"streak": state["streak"], "ephemeralMessage": f"[RULE-01] Fast-Track streak ({state['streak']} > 32). Delegate work via invoke_subagent."}
    return {}


def _log_shadow_decision(conv_id: str, subcommand: str, event: str, res: Dict[str, Any]) -> None:
    """Registra in modalita shadow i potenziali blocchi o avvisi nel file shadow jsonl."""
    shadow_file = os.path.join(_get_hooks_temp_dir_str(), f"shadow_{conv_id}.jsonl")
    decision_val = res.get("decision") or ("warn" if res.get("ephemeralMessage") else "allow")
    record = {
        "timestamp": time.time(), "subcommand": subcommand, "event": event, "conversation_id": conv_id,
        "would_decide": decision_val, "decision": decision_val, "reason": res.get("reason") or res.get("ephemeralMessage") or "",
    }
    with open(shadow_file, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=True) + "\n")


def _sec_attr(name: str, default: Any) -> Any:
    """Risolve dinamicamente un attributo sul modulo stop_evidence senza import circolare."""
    mod = sys.modules.get(f"{__package__}.stop_evidence")
    return getattr(mod, name, default) if mod is not None else default


def _unlink_retry_file_safe(retry_file: Path, reparse_fn: Any) -> bool:
    if retry_file.exists() and not reparse_fn(retry_file.parent) and not reparse_fn(retry_file):
        try:
            retry_file.unlink(missing_ok=True)
            return True
        except OSError:
            return False
    return False


def _read_queue_via_module(proj_root: Path, conv_id: str) -> Optional[Dict[str, Any]]:
    try:
        from _internal.nk_common.oracle_lock import read_queue_state
    except ImportError:
        return None
    try:
        q_res = read_queue_state(proj_root, conv_id)
        return q_res if isinstance(q_res, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def _pick_acs_profile_block(cfg: Dict[str, Any]) -> Dict[str, Any]:
    prof = os.environ.get("NK_MODEL_PROFILE", "generation").strip().lower() or "generation"
    merged: Dict[str, Any] = dict(cfg["autonomous_context_shield"]) if isinstance(cfg.get("autonomous_context_shield"), dict) else {}
    profiles = cfg.get("profiles")
    if isinstance(profiles, dict):
        prof_entry = profiles.get(prof)
        if not isinstance(prof_entry, dict) and prof in ("generation", "carbon"):
            prof_entry = profiles.get("carbon" if prof == "generation" else "generation")
        if isinstance(prof_entry, dict) and isinstance(prof_entry.get("autonomous_context_shield"), dict):
            merged.update(prof_entry["autonomous_context_shield"])
    return merged


def _pos_int(val: Any, default: int) -> int:
    return val if isinstance(val, int) and not isinstance(val, bool) and val >= 1 else default


def _resolve_z3_profile_thresholds(proj_root: Optional[Path] = None) -> Tuple[int, int, int, int, int]:
    """Carica le soglie Z3 + velocity reali per profilo da saturation_thresholds.json."""
    fallback = (_Z3_FALLBACK_TOKENS, _Z3_FALLBACK_STEPS, _VEL_FALLBACK_DELTA, _VEL_FALLBACK_CUR, _VEL_FALLBACK_STEPS)
    try:
        from _internal.nk_common import load_saturation_thresholds

        ws_root = _sec_attr("_WORKSPACE_ROOT", _WORKSPACE_ROOT)
        cfg = load_saturation_thresholds(workspace_root=proj_root or ws_root)
        acs = _pick_acs_profile_block(cfg) if isinstance(cfg, dict) else {}
        if acs:
            return (
                _pos_int(acs.get("z3_tokens"), _Z3_FALLBACK_TOKENS), _pos_int(acs.get("z3_steps"), _Z3_FALLBACK_STEPS),
                _pos_int(acs.get("velocity_jump"), _VEL_FALLBACK_DELTA), _pos_int(acs.get("velocity_floor"), _VEL_FALLBACK_CUR),
                _pos_int(acs.get("velocity_step_floor"), _VEL_FALLBACK_STEPS),
            )
    except (ImportError, OSError, ValueError, TypeError):
        return fallback
    return fallback


def _nonneg_int(val: Any) -> int:
    return val if isinstance(val, int) and not isinstance(val, bool) and val > 0 else 0


def _fg_metrics_hit_z3(fg: Dict[str, Any], proj_root: Optional[Path]) -> bool:
    z3_tokens, z3_steps, _vel_delta, _vel_cur, _vel_steps = _resolve_z3_profile_thresholds(proj_root)
    return _nonneg_int(fg.get("last_actual_tokens")) >= z3_tokens or _nonneg_int(fg.get("steps")) >= z3_steps


def _is_fastguard_z3_active(hooks_dir: Path, conv_id: str, read_fn: Any, proj_root: Optional[Path] = None) -> bool:
    """Verifica da fastguard_<cid>.json se la sessione e in saturazione Z3 (allineata a evaluator.py)."""
    fg = read_fn(hooks_dir / f"fastguard_{conv_id}.json")
    if not isinstance(fg, dict):
        return False
    if fg.get("is_z3") is True:
        return True
    ep = fg.get("compaction_epoch", 0)
    if isinstance(ep, int) and not isinstance(ep, bool) and ep >= 0 and ep in (fg.get("z3_pre_epoch", -1), fg.get("z3_post_epoch", -1)):
        return True
    return _fg_metrics_hit_z3(fg, proj_root)


def _is_compact_pause_active(proj_root: Path, conv_id: str, hooks_dir: Path, read_fn: Any) -> bool:
    """Restituisce True se la sessione e in Z3 o se la coda autonoma e in PAUSED_COMPACT."""
    if _is_fastguard_z3_active(hooks_dir, conv_id, read_fn, proj_root):
        return True
    if conv_id.startswith("default_"):
        return False
    q_state = _read_queue_via_module(proj_root, conv_id)
    return isinstance(q_state, dict) and str(q_state.get("status") or "").strip().upper() == "PAUSED_COMPACT"


def _has_valid_session_grant(proj_root: Path, conv_id: str) -> bool:
    try:
        from _internal.nk_common.session_grant_store import verify_session_grant

        res = verify_session_grant(proj_root, conv_id)
    except (ImportError, OSError, ValueError, TimeoutError):
        return False
    return isinstance(res, dict) and bool(res.get("valid")) and int(res.get("remaining_promotions", 0)) > 0


def _queue_progress_signature(q_state: Dict[str, Any]) -> str:
    payload = {
        "pending": q_state.get("pending_lanes") or [], "completed": q_state.get("completed_lanes") or [],
        "failed": q_state.get("failed_lanes") or [], "used": int(q_state.get("used_promotions", 0)),
    }
    return json.dumps(payload, sort_keys=True, ensure_ascii=True)


def _flush_deferred_z2_idle(proj_root: Path, conv_id: str) -> None:
    try:
        from _internal.nk_common.session_grant_store import flush_deferred_z2

        flush_deferred_z2(proj_root, conv_id=conv_id)
    except (ImportError, OSError, ValueError, TypeError) as exc:
        sys.stderr.write(f"[STOP-DEFERRED-Z2-WARN] {exc}\n")


def _parse_stop_bool(raw: Any, *, default: bool) -> bool:
    """Converte un flag booleano Stop hook gestendo stringhe false/0/no/vuote senza falsi positivi."""
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        low = raw.strip().lower()
        return True if low in ("true", "1", "yes") else (False if low in ("false", "0", "no", "") else default)
    return raw != 0 if isinstance(raw, int) else default


def _extract_stop_flags(payload: Dict[str, Any]) -> Tuple[str, bool, bool]:
    term_reason = extract_termination_reason(payload)
    raw_cont = payload.get("continuationActive") if "continuationActive" in payload else payload.get("continuation_active", False)
    raw_idle = payload.get("fullyIdle") if "fullyIdle" in payload else payload.get("fully_idle", True)
    return term_reason, (raw_cont is True), _parse_stop_bool(raw_idle, default=True)


def _is_terminal_stop(term_reason: str, cont_active: bool) -> bool:
    return cont_active or term_reason in ("ERROR", "USER_CANCELED", "INJECTED_RESPONSE") or term_reason.startswith(("MAX_", "TERMINAL_"))


def _locate_tp_if_missing(ntt_mod: Any, tp_path: Optional[Path], conv_id: str, is_reparse_fn: Any) -> Optional[Path]:
    from pathlib import Path

    if tp_path is not None or conv_id.startswith("default_"):
        return tp_path
    loc_res, loc_code = ntt_mod.locate_transcript(None, conv_id)
    if loc_code != 0 or not loc_res.get("transcript_path"):
        return None
    cand_tp = Path(str(loc_res["transcript_path"]))
    return cand_tp if (cand_tp.is_file() and not is_reparse_fn(cand_tp)) else None


def _resolve_stop_msg_and_tp(tp_path: Optional[Path], msg: str, conv_id: str, is_reparse_fn: Any, extract_msg_fn: Any) -> Tuple[Optional[Path], str]:
    if msg:
        return tp_path, msg
    if tp_path is None and not conv_id.startswith("default_"):
        try:
            import nk_transcript_tools as _ntt

            tp_path = _locate_tp_if_missing(_ntt, tp_path, conv_id, is_reparse_fn)
        except (ImportError, OSError, ValueError, RuntimeError):
            tp_path = None
    if tp_path is not None and tp_path.is_file():
        msg = extract_msg_fn(tp_path)
    return tp_path, msg


def _unlink_stop_latches(retry_file: Path, q_cont_file: Path, reparse_fn: Any) -> bool:
    unlinked_retry = _unlink_retry_file_safe(retry_file, reparse_fn)
    return _unlink_retry_file_safe(q_cont_file, reparse_fn) or unlinked_retry


def _allow_terminal_stop(args: Any, retry_file: Path, q_cont_file: Path, reparse_fn: Any) -> int:
    _unlink_stop_latches(retry_file, q_cont_file, reparse_fn)
    print(json.dumps({"decision": "allow"}, ensure_ascii=True) if args.native_contract else "{}")
    return 0


def _allow_stop_on_compact_pause(args: Any, retry_file: Path, q_cont_file: Path, reparse_fn: Any) -> int:
    _unlink_stop_latches(retry_file, q_cont_file, reparse_fn)
    msg = "[S-OMEGA-COMPACT-PAUSE] Stop consentito in saturazione Z3 / PAUSED_COMPACT per /compact."
    print(json.dumps({"decision": "allow", "reason": msg} if args.native_contract else {"ephemeralMessage": msg}, ensure_ascii=True))
    return 0


def _prepare_stop_tp_msg(payload: Dict[str, Any], conv_id: str, ws_path: Path, script_dir: Path, reparse_fn: Any, extract_msg_fn: Any) -> Tuple[Optional[Path], str]:
    from pathlib import Path

    msg = str(payload.get("content") or payload.get("message") or payload.get("response") or payload.get("last_assistant_message") or payload.get("lastAssistantMessage") or "")
    tp_raw = payload.get("transcriptPath") or payload.get("transcript_path")
    tp_path: Optional[Path] = Path(str(tp_raw)) if tp_raw and Path(str(tp_raw)).is_file() and not reparse_fn(Path(str(tp_raw))) else None
    for p_cand in (ws_path / "scripts", script_dir):
        if p_cand.exists() and str(p_cand) not in sys.path:
            sys.path.insert(0, str(p_cand))
    return _resolve_stop_msg_and_tp(tp_path, msg, conv_id, reparse_fn, extract_msg_fn)


def _eval_autonomous_queue_continuation(proj_root: Path, conv_id: str, hooks_dir: Path, read_fn: Any) -> Optional[Tuple[str, Dict[str, Any]]]:
    if conv_id.startswith("default_"):
        return None
    try:
        from _internal.nk_common.oracle_lock import is_stop_queue_requested

        if is_stop_queue_requested(proj_root):
            return None
    except (ImportError, OSError):
        pass
    q_state = _read_queue_via_module(proj_root, conv_id)
    if not isinstance(q_state, dict):
        return None
    q_status, pending = str(q_state.get("status") or "").strip().upper(), q_state.get("pending_lanes")
    if q_status != "RUNNING" or not (isinstance(pending, list) and len(pending) > 0):
        return None
    if str(q_state.get("mode") or "").strip().upper() == "B":
        spawns = int(q_state.get("spawn_count") or 0)
        max_sp = int(q_state.get("max_spawns_per_batch") or 10)
        if spawns >= max_sp:
            return None
    if not _has_valid_session_grant(proj_root, conv_id):
        if str(q_state.get("mode") or "AUTO").strip().upper() in ("A", "AUTO") and len(pending) <= 3:
            wave_a = str(q_state.get("active_wave") or "S-OMEGA").strip() or "S-OMEGA"
            return f"[S-OMEGA-QUEUE] Wave {wave_a} Mode A active (grant missing/expired; renew grant or escalate); pending_lanes={len(pending)}.", q_state
        return None
    if _is_fastguard_z3_active(hooks_dir, conv_id, read_fn, proj_root):
        return None
    wave = str(q_state.get("active_wave") or "S-OMEGA").strip() or "S-OMEGA"
    return f"[S-OMEGA-QUEUE] Wave {wave} active (status={q_status}, pending_lanes={len(pending)}); continue.", q_state


def _verify_stop_evidence(tp_path: Optional[Path], msg: str, conv_id: str, payload: Dict[str, Any], proj_root: Path, is_reparse_fn: Any, extract_msg_fn: Any) -> Tuple[bool, Optional[Path], str]:
    """Verifica evidenze CLI o MCP HMAC in fail-closed (nessun bypass su tp_path None)."""
    has_vez_key = "verifiedExitZero" in payload or "verified_exit_zero" in payload
    raw_vez = payload.get("verifiedExitZero") if "verifiedExitZero" in payload else payload.get("verified_exit_zero")
    if has_vez_key and raw_vez is not True:
        return False, tp_path, msg
    try:
        import nk_transcript_tools as _ntt

        tp_path = _locate_tp_if_missing(_ntt, tp_path, conv_id, is_reparse_fn)
        if tp_path is None or not tp_path.is_file():
            return False, tp_path, msg
        eff_msg = msg or extract_msg_fn(tp_path)
        try:
            ev_res, _ = _ntt.check_evidence(tp_path, eff_msg, repo_root=proj_root)
        except TypeError:
            ev_res, _ = _ntt.check_evidence(tp_path, eff_msg)
        return bool(ev_res.get("passed")) and bool(ev_res.get("verified_exit_zero")), tp_path, eff_msg
    except (ImportError, OSError, ValueError, RuntimeError):
        return False, tp_path, msg
