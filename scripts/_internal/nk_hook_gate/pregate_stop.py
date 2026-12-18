"""Pre-gate veloce pure-stdlib per evento Stop (superset _CERT_RE e idle skip Z0+ckpt) per nk_hook_gate."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import sys

from _internal.nk_common.host_adapter import extract_termination_reason, resolve_host_transcript_path

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, Dict, Mapping, Optional

_STOP_CERT_HINTS = (
    "converged_optimal", "100% pass", "100% verified", "all tests pass", "0 fail", "exit_code 0", "exit code 0",
    "fatto e verificato", "tutti i test passano", "tutti i test superati", "tutti i controlli superati",
    "pronta per andare online", "pronto per andare online", "100% verificato", "100% superati",
)
_STOP_CERT_FAST_RE = re.compile(
    r"(\bCONVERGED_OPTIMAL\b|\b\d+\s*/\s*\d+\s+PASS(?:ED)?\b|\b100(?:\.0+)?%\s*(?:PASS(?:ED)?|VERIFIED)\b"
    r"|\ball\s+tests?\s+pass(?:ed|ing)?\b|\b0\s+fail(?:ed|ures?)\b|\bEXIT[_\s]+(?:CODE\s+)?0\b"
    r"|(?:✅\s*)?\bfatto\s+e\s+verificato\b"
    r"|(?<!\bnon\s)(?<!\bnon\s[eè]\s)\btutto\s+(?:[eè]\s+)?verificato\b"
    r"|\btutti\s+i\s+(?:test|controlli)\s+(?:passano|superati)\b"
    r"|\bpront[ao]\s+per\s+(?:andare\s+online|il\s+deploy)\b"
    r"|\b100(?:\.0+)?%\s*(?:verificat[oi]|superat[oi])\b)",
    re.IGNORECASE,
)
_STOP_FENCED_RE = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")
_IDLE_SKIP_Z1_TOKENS = 250_000
_IDLE_SKIP_Z2_STEPS = 150
_STANDARD_IDLE_Z1_TOKENS = 80_000
_STANDARD_IDLE_Z2_STEPS = 85


def _pf_attr(name: str) -> Any:
    mod = sys.modules.get("_internal.nk_hook_gate.pregate_fast")
    if mod is None:
        import importlib

        mod = importlib.import_module("_internal.nk_hook_gate.pregate_fast")
    return getattr(mod, name)


def _pos_stop_int(raw: Any, default: int) -> int:
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1 else default


def _read_cached_acs_thresholds(hdir: Optional[str], is_std: bool, prof: str, def_tok: int, def_steps: int) -> tuple[int, int]:
    if hdir and isinstance(cache := _read_json_dict_fast(os.path.join(hdir, "acs_thresholds_cache.json")), dict):
        if isinstance(doc := cache.get("doc"), dict) and isinstance(profs := doc.get("profiles"), dict):
            blk = profs.get("standard" if is_std else prof) or (None if is_std else profs.get("generation"))
            if isinstance(blk, dict) and isinstance(acs := blk.get("autonomous_context_shield"), dict):
                return _pos_stop_int(acs.get("z1_tokens"), def_tok), _pos_stop_int(acs.get("z2_steps"), def_steps)
    return def_tok, def_steps


def _idle_skip_thresholds(env: Optional[Mapping[str, str]] = None, hdir: Optional[str] = None) -> tuple[int, int]:
    eff_env = os.environ if env is None else env
    prof = str(eff_env.get("NK_MODEL_PROFILE", "generation") or "generation").strip().lower()
    is_std = prof in ("standard", "flash")
    def_tok = _STANDARD_IDLE_Z1_TOKENS if is_std else _IDLE_SKIP_Z1_TOKENS
    def_steps = _STANDARD_IDLE_Z2_STEPS if is_std else _IDLE_SKIP_Z2_STEPS
    return _read_cached_acs_thresholds(hdir, is_std, prof, def_tok, def_steps)


def _pregate_stop_cid(args: Any, payload: Dict[str, Any]) -> tuple[str, bool]:
    safe_cid_fn = _pf_attr("_pregate_safe_cid")
    for raw in (args.conversation_id, payload.get("conversationId"), payload.get("conversation_id"), os.environ.get("NK_CONVERSATION_ID")):
        if safe_cid_fn(raw):
            return str(raw), str(raw).startswith("default_")
    ws = os.path.dirname(_pf_attr("_prod_scripts_dir_fallback")())
    return f"default_{hashlib.sha256(os.path.realpath(ws).lower().encode('utf-8')).hexdigest()[:10]}", True


_NON_ACTIVE_QUEUE_STATUSES = frozenset((
    "COMPLETED", "FAILED", "REVOKED", "IDLE", "PAUSED_TIER_C", "PAUSED_LS_UNREACHABLE", "STOPPED",
))
_NON_QUEUE_META_ENTRIES = frozenset(("queue_archives", "STOP_QUEUE", "night_orchestrator.pid"))


def _is_active_queue_json(path: str) -> bool:
    doc = _read_json_dict_fast(path)
    if doc is None:
        return True
    st = str(doc.get("status") or "").strip().upper()
    if not st:
        return True
    return st not in _NON_ACTIVE_QUEUE_STATUSES


def _dir_has_any_entry(qdir: str, conv_id: str = "", depth: int = 0) -> bool:
    if not os.path.lexists(qdir):
        return False
    if os.path.islink(qdir) or not os.path.isdir(qdir):
        return True
    if conv_id and os.path.lexists(os.path.join(qdir, f"deferred_z2_{conv_id}.json")):
        return True
    if os.path.lexists(os.path.join(qdir, "STOP_QUEUE")):
        return False
    try:
        with os.scandir(qdir) as it:
            for ent in it:
                nm = ent.name
                if nm in _NON_QUEUE_META_ENTRIES or nm.lower().startswith("morning_report_"):
                    continue
                if ent.is_dir(follow_symlinks=False):
                    if depth == 0 and _dir_has_any_entry(ent.path, conv_id, depth=1):
                        return True
                    continue
                if nm.endswith(".json"):
                    if _is_active_queue_json(ent.path):
                        return True
                    continue
                return True
        return False
    except OSError:
        return True


def _resolve_queue_home_and_la(eff_env: Mapping[str, str]) -> tuple[str, str]:
    home_dir = str(eff_env.get("HOME", "")).strip() or (os.path.expanduser("~") if eff_env is os.environ else "")
    la = str(eff_env.get("LOCALAPPDATA", "")).strip() or (os.path.join(home_dir, "AppData", "Local") if home_dir else "")
    return home_dir, la


def _iter_queue_dirs(eff_env: Mapping[str, str]) -> list[str]:
    home_dir, la = _resolve_queue_home_and_la(eff_env)
    cands = (
        (la, ("nk_hub", "queues")),
        (home_dir, (".local", "share", "nk_hub", "queues")),
        (str(eff_env.get("NK_TEST_EX06_ROOT", "")).strip(), ("queues",)),
        (str(eff_env.get("XDG_DATA_HOME", "")).strip(), ("nk_hub", "queues")),
    )
    return [os.path.join(base, *parts) for base, parts in cands if base]


def _read_json_dict_fast(path: str) -> Optional[Dict[str, Any]]:
    try:
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400) != 0 or not stat.S_ISREG(st.st_mode):
            return None
        with open(path, "r", encoding="utf-8") as fh:
            import json

            obj = json.load(fh)
        return obj if isinstance(obj, dict) else None
    except (OSError, UnicodeDecodeError, ValueError, TypeError):
        return None


def _is_fastguard_z0(
    fg: Dict[str, Any], *, env: Optional[Mapping[str, str]] = None, hdir: Optional[str] = None,
) -> tuple[bool, int]:
    if fg.get("is_z3") is True:
        return False, -1
    ep = fg.get("compaction_epoch")
    if isinstance(ep, bool) or not isinstance(ep, int) or ep < 0:
        return False, -1
    for k in ("z2_pre_epoch", "z3_pre_epoch", "z3_post_epoch"):
        if fg.get(k) == ep:
            return False, -1
    max_tok, max_steps = _idle_skip_thresholds(env, hdir=hdir)
    toks = fg.get("last_actual_tokens", 0)
    steps = fg.get("steps", 0)
    if isinstance(toks, bool) or not isinstance(toks, int) or toks >= max_tok:
        return False, -1
    if isinstance(steps, bool) or not isinstance(steps, int) or steps >= max_steps:
        return False, -1
    return True, ep


def _ckpt_matches_stat(ckpt: Dict[str, Any], st: os.stat_result) -> bool:
    """True se il checkpoint Stop corrisponde a dimensione, mtime e stato idle del transcript."""
    c_sz, c_mt = ckpt.get("size"), ckpt.get("mtime_ns")
    if not (
        isinstance(c_sz, int) and not isinstance(c_sz, bool) and c_sz == st.st_size
        and isinstance(c_mt, int) and not isinstance(c_mt, bool) and c_mt == st.st_mtime_ns
    ):
        return False
    return ckpt.get("spawned") is not False or ckpt.get("z0_idle") is True


def _can_skip_idle_ckpt(
    conv_id: str, tp_path: str, hdir: Optional[str], *, env: Optional[Mapping[str, str]] = None,
) -> bool:
    eff_hdir = hdir if hdir is not None else _pf_attr("_pregate_resolve_hooks_dir")()
    if not eff_hdir or not tp_path:
        return False
    try:
        st = os.lstat(tp_path)
        if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400) != 0 or not stat.S_ISREG(st.st_mode):
            return False
    except OSError:
        return False
    fg = _read_json_dict_fast(os.path.join(eff_hdir, f"fastguard_{conv_id}.json"))
    ckpt = _read_json_dict_fast(os.path.join(eff_hdir, f"stop_ckpt_{conv_id}.json"))
    if fg is None or ckpt is None:
        return False
    z0_ok, ep = _is_fastguard_z0(fg, env=env, hdir=eff_hdir)
    if not z0_ok or ckpt.get("epoch") != ep:
        return False
    return _ckpt_matches_stat(ckpt, st)


def _resolve_stop_tp_cand(conv_id: str, is_def: bool, payload: Dict[str, Any]) -> str:
    raw_tp = payload.get("transcriptPath") or payload.get("transcript_path")
    if isinstance(raw_tp, str) and raw_tp.strip():
        return raw_tp.strip()
    if not is_def:
        try:
            cand = str(resolve_host_transcript_path(conv_id))
        except ValueError:
            cand = ""
        if cand and os.path.lexists(cand):
            return cand
    return ""


def _resolve_repo_h12(project_root: Optional[str]) -> str:
    if isinstance(project_root, str) and project_root.strip():
        norm = os.path.realpath(project_root).lower().replace("/", "\\").rstrip("\\")
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]
    return ""


def _has_pending_queue_or_deferred(
    conv_id: str, hdir: Optional[str], eff_env: Mapping[str, str], *, project_root: Optional[str] = None,
) -> bool:
    if hdir and os.path.lexists(os.path.join(hdir, f"deferred_z2_{conv_id}.json")):
        return True
    repo_h12 = _resolve_repo_h12(project_root)
    qdirs = _iter_queue_dirs(eff_env)
    for qdir in qdirs:
        if os.path.lexists(os.path.join(qdir, f"deferred_z2_{conv_id}.json")):
            return True
    if project_root and os.path.lexists(os.path.join(project_root, "STOP_QUEUE")):
        return False
    if repo_h12 and any(os.path.lexists(os.path.join(qdir, repo_h12, "STOP_QUEUE")) for qdir in qdirs):
        return False
    if env_q := str(eff_env.get("NK_AUTONOMOUS_QUEUE_PATH", "")).strip():
        qp = os.path.join(env_q, "active_queue.json") if os.path.isdir(env_q) else env_q
        if os.path.lexists(os.path.join(os.path.dirname(qp), "STOP_QUEUE")):
            return False
        return _is_active_queue_json(qp) if os.path.lexists(qp) else True
    for qdir in qdirs:
        q_chk = os.path.join(qdir, repo_h12) if repo_h12 else qdir
        if _dir_has_any_entry(q_chk, conv_id):
            return True
    return False


def _eff_stop_proj_root(payload: Dict[str, Any], project_root: Optional[str]) -> Optional[str]:
    eff_proj = project_root or payload.get("project_root") or payload.get("projectRoot") or payload.get("workspacePath") or payload.get("workspace_path") or payload.get("workspace_root") or payload.get("cwd")
    if isinstance(eff_proj, str) and eff_proj.strip():
        return eff_proj.strip()
    ws_list = payload.get("workspacePaths") or payload.get("workspace_paths")
    if isinstance(ws_list, list):
        for item in ws_list:
            if isinstance(item, str) and item.strip():
                return item.strip()
    return None


def _stop_has_pending_queue_or_tp(
    conv_id: str, is_def: bool, term_reason: str, cont_active: bool, fully_idle: bool,
    payload: Dict[str, Any], hdir: Optional[str] = None, *, env: Optional[Mapping[str, str]] = None, project_root: Optional[str] = None,
) -> bool:
    eff_env = env if env is not None else os.environ
    if not is_def and _has_pending_queue_or_deferred(conv_id, hdir, eff_env, project_root=_eff_stop_proj_root(payload, project_root)):
        return True
    tp_cand = _resolve_stop_tp_cand(conv_id, is_def, payload)
    if term_reason == "NO_TOOL_CALL" and fully_idle and not cont_active:
        return not _can_skip_idle_ckpt(conv_id, tp_cand, hdir, env=eff_env) if tp_cand else False
    return bool(tp_cand and not _stop_extract_msg(payload))


def _emit_stop_allow(native_contract: bool) -> int:
    print('{"decision": "allow"}' if native_contract else "{}")
    return 0


def _parse_stop_bool(raw: Any, default: bool = True) -> bool:
    """Converte un flag booleano Stop evitando falsi positivi su stringhe false/0/no/off."""
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off", ""):
            return False
        return default
    if isinstance(raw, int):
        return raw != 0
    return default


def _stop_extract_meta(payload: Dict[str, Any]) -> tuple[str, bool, bool]:
    term_reason = extract_termination_reason(payload)
    raw_cont = payload.get("continuationActive") if "continuationActive" in payload else payload.get("continuation_active", False)
    raw_idle = payload.get("fullyIdle") if "fullyIdle" in payload else payload.get("fully_idle", True)
    return term_reason, (raw_cont is True), _parse_stop_bool(raw_idle, default=True)


def _stop_is_early_allow(term_reason: str, cont_active: bool) -> bool:
    return cont_active or term_reason in ("ERROR", "USER_CANCELED", "INJECTED_RESPONSE") or term_reason.startswith(("MAX_", "TERMINAL_"))


def _stop_extract_msg(payload: Dict[str, Any]) -> str:
    return str(payload.get("content") or payload.get("message") or payload.get("response") or payload.get("last_assistant_message") or payload.get("lastAssistantMessage") or "")


def _strip_stop_code_spans(msg: str) -> str:
    """Rimuove solo fenced code block prima della verifica claim (preserva backtick inline e blockquote)."""
    return _STOP_FENCED_RE.sub(" ", msg or "")


def _stop_needs_slow_path(
    conv_id: str, is_def: bool, term_reason: str, cont_active: bool, fully_idle: bool,
    payload: Dict[str, Any], hdir: Optional[str] = None, *, env: Optional[Mapping[str, str]] = None, project_root: Optional[str] = None,
) -> bool:
    msg = _stop_extract_msg(payload)
    if msg and _STOP_CERT_FAST_RE.search(_strip_stop_code_spans(msg)):
        return True
    return _stop_has_pending_queue_or_tp(conv_id, is_def, term_reason, cont_active, fully_idle, payload, hdir=hdir, env=env, project_root=project_root)


def _decode_pregate_stdin_arg(stdin_text: Any) -> str:
    """Converte stdin_text (str/bytes/altro) in str UTF-8 senza eccezioni."""
    return stdin_text.decode("utf-8", errors="replace") if isinstance(stdin_text, (bytes, bytearray)) else str(stdin_text)


def _try_pregate_stop_fast(
    args: Any, *, stdin_text: Optional[str] = None, env: Optional[Mapping[str, str]] = None,
) -> Optional[int]:
    """Zero-import fast pre-gate per Stop pulito privo di claim certificativi, retry o code attive."""
    eff_env = env if env is not None else os.environ
    if args.subcommand != "stop-evidence" or args.event != "Stop" or args.shadow or str(eff_env.get("NK_HOOK_DEBUG", "")).strip():
        return None
    from_arg = stdin_text is not None
    raw_stdin = _decode_pregate_stdin_arg(stdin_text) if from_arg else _pf_attr("_pregate_read_stdin_raw")()
    if raw_stdin is None:
        return None
    if (payload := _pf_attr("_pregate_parse_payload")(raw_stdin)) is None or (hdir := _pf_attr("_pregate_resolve_hooks_dir")()) is None:
        if not from_arg:
            _pf_attr("_pregate_restore_stdin")(raw_stdin)
        return None
    conv_id, is_def = _pregate_stop_cid(args, payload)
    if any(os.path.lexists(os.path.join(hdir, f"{pfx}_{conv_id}.json")) for pfx in ("stop_retry", "queue_cont", "deferred_z2")):
        if not from_arg:
            _pf_attr("_pregate_restore_stdin")(raw_stdin)
        return None
    term_reason, cont_active, fully_idle = _stop_extract_meta(payload)
    if _stop_is_early_allow(term_reason, cont_active):
        return _emit_stop_allow(args.native_contract)
    proj_root = getattr(args, "project_root", None)
    if _stop_needs_slow_path(conv_id, is_def, term_reason, cont_active, fully_idle, payload, hdir=hdir, env=eff_env, project_root=proj_root):
        if not from_arg:
            _pf_attr("_pregate_restore_stdin")(raw_stdin)
        return None
    return _emit_stop_allow(args.native_contract)
