"""Spawn Z2 background, controllo mutex/WAL e gate L0 one-shot (pure stdlib)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

from _internal.nk_acs_fastguard.anchor_reader import (  # noqa: F401
    _allow_anchor_turn, _apply_anchor_rec, _extract_latest_promo, _find_promo_ms,
    _parse_anchor_iso_ts, _parse_promo_rec, _read_anchor_meta, _read_tail_8k, _read_tail_bytes,
    _scan_anchor_candidate, _scan_root_anchors,
)
from _internal.nk_acs_fastguard.constants import (
    _ERROR_ACCESS_DENIED, _SCRIPT_DIR, _SUBPROCESS_DETACHED, _SYNCHRONIZE,
    _WAL_ACTIVE_AGE_SEC, _WORKSPACE_ROOT, _Z2_COOLDOWN_SEC, _fg_attr, _get_k32,
    _is_safe_file, _stat_safe_file, _warn_stderr,
)
from _internal.nk_common.constants import DEFAULT_MILESTONE_ID, ONBOARDING_TRIGGERS  # noqa: F401
from _internal.nk_common.io import atomic_write_json
from _internal.nk_common.paths import iter_hooks_temp_dir_candidates
from _internal.nk_common.staging_manifest import is_reparse_entry
from _internal.nk_common.wal_scope import has_scoped_active_wal

_CONFIRMED_FSM_STATES = frozenset(("CONFIRMED", "BYPASSED"))
_PENDING_FSM_STATES = frozenset(("AWAIT_CONFIRM", "ARMED"))
_ZW_TRANS = str.maketrans("", "", "\u200b\u200c\u200d\u2060\ufeff")
_CONFIRM_L0_PHRASES_CACHE: Optional[frozenset[str]] = None
_L0_NAMES = frozenset(("_is_l0_exempt_fast", "_read_last_user_prompt", "_extract_user_from_line", "_strip_xml_wrapper_fast", "_PURE_L0_EXEMPT", "_validate_handoff_exempt_fast", "_extract_user_raw_text"))


def strip_zero_width_chars(text: str) -> str:
    return (text or "").translate(_ZW_TRANS)


def _l0_mod() -> Any:
    from _internal.nk_acs_fastguard import l0_exempt_rules as m
    return m


def _aq_mod() -> Any:
    from _internal.nk_common import autonomous_queue as m
    return m


def _ef_mod() -> Any:
    from _internal.nk_common import epistemic_firewall_rules as m
    return m


def __getattr__(name: str) -> Any:
    if name in _L0_NAMES:
        return getattr(_l0_mod(), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def flush_deferred_z2(repo_root: Union[str, Path], conv_id: Optional[str] = None, *, key_path: Optional[Union[str, Path]] = None) -> bool:
    return _aq_mod().flush_deferred_z2(repo_root, conv_id, key_path=key_path)


def maybe_issue_host_session_grant(repo_root: Optional[Union[str, Path]], conv_id: str, prompt_sha: str, *, key_path: Optional[Union[str, Path]] = None) -> Optional[Dict[str, Any]]:
    return _aq_mod().maybe_issue_host_session_grant(repo_root, conv_id, prompt_sha, key_path=key_path)


def record_deferred_z2_latch(repo_root: Union[str, Path], tp_path: str, conv_id: str, milestone_id: str, turn_val: int, script_path: str, *, key_path: Optional[Union[str, Path]] = None) -> Path:
    return _aq_mod().record_deferred_z2_latch(repo_root, tp_path, conv_id, milestone_id, turn_val, script_path, key_path=key_path)


def sign_l0_gate_payload(record: Mapping[str, Any], *, repo_root: Optional[Union[str, Path]] = None, conv_id: Optional[str] = None, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    return _aq_mod().sign_l0_gate_payload(record, repo_root=repo_root, conv_id=conv_id, key_path=key_path)


def verify_l0_gate_hmac(gdata: Mapping[str, Any], conv_id: str = "", repo_root: Optional[Union[str, Path]] = None, *, key_path: Optional[Union[str, Path]] = None) -> bool:
    return _aq_mod().verify_l0_gate_hmac(gdata, conv_id=conv_id, repo_root=repo_root, key_path=key_path)


def check_passive_v2_tiered_content(meta: Dict[str, Any]) -> List[Dict[str, str]]:
    return _ef_mod().check_passive_v2_tiered_content(meta)


def detect_outbound_handoff_intent_fast(text: str) -> str | None:
    return _ef_mod().detect_outbound_handoff_intent_fast(text)


def evaluate_epistemic_firewall_rules(text: str, mode: str = "auto", is_state_handoff: bool = False, is_brief_scope: bool = False) -> Tuple[List[Dict[str, str]], Dict[str, Any]]:
    return _ef_mod().evaluate_epistemic_firewall_rules(text, mode=mode, is_state_handoff=is_state_handoff, is_brief_scope=is_brief_scope)


def extract_t12_scan_lines(text: str) -> Tuple[List[str], List[str]]:
    return _ef_mod().extract_t12_scan_lines(text)


def has_unprohibited_pattern(line_s: str, pat: re.Pattern[str], prohibition_re: re.Pattern[str] = None) -> bool:  # type: ignore[assignment]
    return _ef_mod().has_unprohibited_pattern(line_s, pat) if prohibition_re is None else _ef_mod().has_unprohibited_pattern(line_s, pat, prohibition_re)


def has_unprohibited_smuggle(line_s: str, prohibition_re: re.Pattern[str] = None) -> bool:  # type: ignore[assignment]
    return _ef_mod().has_unprohibited_smuggle(line_s) if prohibition_re is None else _ef_mod().has_unprohibited_smuggle(line_s, prohibition_re)


def _confirm_l0_phrases() -> frozenset[str]:
    global _CONFIRM_L0_PHRASES_CACHE
    if _CONFIRM_L0_PHRASES_CACHE is None:
        _CONFIRM_L0_PHRASES_CACHE = frozenset(_l0_mod()._PURE_L0_EXEMPT) - frozenset(ONBOARDING_TRIGGERS)
    return _CONFIRM_L0_PHRASES_CACHE


def _is_batch_mutex_busy(roots: List[str]) -> bool:
    """Controlla OpenMutexW su Global\\ e Local\\ NK_RepoBatchLock_<hash16>."""
    ctypes_mod, k32 = _fg_attr("_get_k32", _get_k32)()
    if k32 is None or ctypes_mod is None:
        return False
    seen = set()
    for root in roots:
        h16 = hashlib.sha256(os.path.realpath(root).lower().replace("/", "\\").rstrip("\\").encode("utf-8")).hexdigest()[:16]
        if h16 in seen:
            continue
        seen.add(h16)
        for prefix in ("Global", "Local"):
            ctypes_mod.set_last_error(0)
            if handle := k32.OpenMutexW(_SYNCHRONIZE, False, f"{prefix}\\NK_RepoBatchLock_{h16}"):
                k32.CloseHandle(handle)
                return True
            if ctypes_mod.get_last_error() == _ERROR_ACCESS_DENIED:
                return True
    return False


def _has_active_wal(roots: List[str]) -> bool:
    """Verifica i soli file .wal 2PC attivi appartenenti alle root indicate (scoped)."""
    return has_scoped_active_wal(roots, max_age_sec=_WAL_ACTIVE_AGE_SEC)


def _resolve_handoff_script() -> Optional[str]:
    scr_dir, ws_root = str(_fg_attr("_SCRIPT_DIR", _SCRIPT_DIR)), str(_fg_attr("_WORKSPACE_ROOT", _WORKSPACE_ROOT))
    handoff_script = os.path.join(scr_dir, "nk_session_handoff.py")
    if not os.path.isfile(handoff_script):
        handoff_script = os.path.join(ws_root, "scripts", "nk_session_handoff.py")
    return handoff_script if _is_safe_file(handoff_script) is not None else None


def _defer_z2_on_busy(roots: List[str], tp_path: str, conv_id: str, payload: Dict[str, Any], handoff_script: str) -> None:
    if not roots or not tp_path:
        return
    milestone_id, turn_val = _read_anchor_meta(roots, payload, conv_id=conv_id, default_turn=0)
    try:
        record_deferred_z2_latch(roots[0], tp_path, conv_id, milestone_id, turn_val, handoff_script)
    except (OSError, ValueError) as exc:
        _warn_stderr("z2_defer_failed", f"conv_id={conv_id} reason={exc}")


def _maybe_spawn_z2(roots: List[str], tp_path: str, conv_id: str, payload: Dict[str, Any], state: Dict[str, Any], cooldown_s: float = _Z2_COOLDOWN_SEC) -> None:
    """Avvia nk_session_handoff.py detached live o registra latch differito su contesa mutex/WAL."""
    now, epoch = time.time(), int(state.get("compaction_epoch", 0))
    if int(state.get("z2_last_spawn_epoch", -1)) == epoch and (now - float(state.get("z2_last_spawn_ts", 0.0))) < cooldown_s:
        return
    if (handoff_script := _resolve_handoff_script()) is None:
        return
    if _fg_attr("_is_batch_mutex_busy", _is_batch_mutex_busy)(roots) or _fg_attr("_has_active_wal", _has_active_wal)(roots):
        _defer_z2_on_busy(roots, tp_path, conv_id, payload, handoff_script)
        return
    milestone_id, turn_val = _read_anchor_meta(roots, payload, conv_id=conv_id, default_turn=0)
    _opt, spawn_cwd = "-" * 2, tempfile.gettempdir()
    cmd = [sys.executable, "-I", "-B", "-u", handoff_script, f"{_opt}auto-checkpoint", "--project-root", roots[0], "--transcript", tp_path, "--conversation-id", conv_id, f"{_opt}milestone-id", milestone_id, f"{_opt}turn", str(turn_val)]
    try:
        if sys.platform == "win32":
            subprocess.Popen(cmd, cwd=spawn_cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, creationflags=_SUBPROCESS_DETACHED)
        else:
            subprocess.Popen(cmd, cwd=spawn_cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)
        state["z2_last_spawn_ts"], state["z2_last_spawn_epoch"] = now, epoch
    except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        _warn_stderr("z2_spawn_failed", f"conv_id={conv_id} reason={exc}")


def write_signed_l0_gate(gate_file: str, record: Dict[str, Any], *, repo_root: Optional[str] = None, conv_id: Optional[str] = None, key_path: Optional[str] = None) -> Dict[str, Any]:
    """Scrive atomicamente l0_gate_<cid>.json firmato con HMAC-SHA256 EX-06."""
    signed = sign_l0_gate_payload(record, repo_root=repo_root, conv_id=conv_id, key_path=key_path)
    ok, err = atomic_write_json(gate_file, signed, sort_keys=True, ensure_parent=True, fsync_data=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura l0_gate firmata fallita: {err}")
    return signed


def _load_verified_l0_gate(gate_file: str, prompt_sha: str, *, conv_id: str = "", repo_root: Optional[str] = None, key_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if _stat_safe_file(gate_file) is None:
        return None
    try:
        with open(gate_file, "r", encoding="utf-8") as gf:
            gdata = json.load(gf)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError):
        return None
    if not isinstance(gdata, dict) or gdata.get("turn_prompt_sha256") != prompt_sha:
        return None
    return gdata if verify_l0_gate_hmac(gdata, conv_id=conv_id, repo_root=repo_root, key_path=key_path) else None


def _gate_file_matches(gate_file: str, prompt_sha: str, *, conv_id: str = "", repo_root: Optional[str] = None, key_path: Optional[str] = None) -> bool:
    return _load_verified_l0_gate(gate_file, prompt_sha, conv_id=conv_id, repo_root=repo_root, key_path=key_path) is not None


def _find_verified_l0_gate(hooks_dir: Optional[str], conv_id: str, prompt_sha: str, *, repo_root: Optional[str] = None) -> Optional[Dict[str, Any]]:
    fname = f"l0_gate_{conv_id}.json"
    return next((g for d in iter_hooks_temp_dir_candidates(hooks_dir) if (g := _load_verified_l0_gate(os.path.join(str(d), fname), prompt_sha, conv_id=conv_id, repo_root=repo_root)) is not None), None)


def _is_user_l0_confirmation(raw_prompt: str) -> bool:
    clean = strip_zero_width_chars(raw_prompt or "").strip().lower()
    norm = " ".join(clean.replace("!", "").replace(".", "").replace(",", "").replace("-", " ").replace("_", " ").split())
    return norm in _confirm_l0_phrases()


def _read_prev_non_confirm_sha(tp_path: str) -> str:
    if (fsize := _is_safe_file(tp_path)) is None or fsize <= 0:
        return ""
    try:
        lines = _read_tail_bytes(tp_path, fsize, 131072).decode("utf-8", errors="replace").splitlines()
    except (OSError, UnicodeDecodeError):
        return ""
    l0m = _l0_mod()
    for raw_ln in reversed(lines):
        extracted = l0m._extract_user_from_line(raw_ln)
        if not extracted or _is_user_l0_confirmation(extracted) or l0m._is_l0_exempt_fast(extracted):
            continue
        return hashlib.sha256(" ".join(extracted.split()).encode("utf-8")).hexdigest()
    return ""


def _issue_grant_once(eff_root: str, conv_id: str, prompt_sha: str, state: Dict[str, Any]) -> None:
    if not prompt_sha or prompt_sha in (state.get("last_granted_prompt_sha"), state.get("grant_issued_prompt_sha")):
        return
    maybe_issue_host_session_grant(eff_root, conv_id, prompt_sha)
    state["last_granted_prompt_sha"] = state["grant_issued_prompt_sha"] = prompt_sha


def _apply_confirm_gate_grant(gdata: Dict[str, Any], eff_root: str, conv_id: str, pending_sha: str, state: Dict[str, Any]) -> None:
    if str(gdata.get("fsm_state") or "").strip().upper() in (_PENDING_FSM_STATES | _CONFIRMED_FSM_STATES):
        _issue_grant_once(eff_root, conv_id, pending_sha, state)
    state["l0_pending_confirm_sha"] = ""


def _maybe_grant_on_confirm_turn(tp_path: str, hooks_dir: str, conv_id: str, eff_root: str, last_prompt: str, state: Dict[str, Any]) -> None:
    if not _is_user_l0_confirmation(last_prompt):
        return
    pending_sha = str(state.get("l0_pending_confirm_sha") or "") or _read_prev_non_confirm_sha(tp_path)
    if not pending_sha or pending_sha in (state.get("last_granted_prompt_sha"), state.get("grant_issued_prompt_sha")):
        state["l0_pending_confirm_sha"] = ""
        return
    if (gdata := _find_verified_l0_gate(hooks_dir, conv_id, pending_sha, repo_root=eff_root)) is not None:
        _apply_confirm_gate_grant(gdata, eff_root, conv_id, pending_sha, state)


def _handle_verified_l0_gate(gdata: Dict[str, Any], eff_root: str, conv_id: str, prompt_sha: str, state: Dict[str, Any]) -> None:
    state["verified_l0_prompt_sha"] = prompt_sha
    fsm = str(gdata.get("fsm_state") or "").strip().upper()
    if fsm in _CONFIRMED_FSM_STATES:
        _issue_grant_once(eff_root, conv_id, prompt_sha, state)
        state["l0_pending_confirm_sha"] = ""
    elif fsm in _PENDING_FSM_STATES:
        already_granted = prompt_sha in (state.get("last_granted_prompt_sha"), state.get("grant_issued_prompt_sha"))
        state["l0_pending_confirm_sha"] = "" if already_granted else prompt_sha
    else:
        state["l0_pending_confirm_sha"] = ""


def _record_l0_enforcement(state: Dict[str, Any], prompt_sha: str, epoch: int) -> Optional[str]:
    if str(state.get("enforced_prompt_sha256") or "") == prompt_sha and int(state.get("enforced_epoch", -1)) == epoch:
        return None
    state["enforced_prompt_sha256"], state["enforced_epoch"] = prompt_sha, epoch
    return "[RULE-00.6-ENFORCE] Prompt o task incrementale senza gate L0 verificato: esegui vibe_sprint_router.py --meta-prompt-gate ed esponi lo Specchio Concettuale L0 visibile prima di agire."


def _check_l0_gate_one_shot(tp_path: str, conv_id: str, hooks_dir: Optional[str], state: Dict[str, Any], epoch: int, root: Optional[str] = None) -> Optional[str]:
    """Verifica presenza HMAC L0 gate per l'ultimo prompt utente e gestisce grant L0 confermati."""
    l0m = _l0_mod()
    if not hooks_dir or not tp_path or not (last_prompt := l0m._read_last_user_prompt(tp_path)):
        return None
    eff_root = root or str(_fg_attr("_WORKSPACE_ROOT", _WORKSPACE_ROOT))
    if l0m._is_l0_exempt_fast(last_prompt):
        _maybe_grant_on_confirm_turn(tp_path, hooks_dir, conv_id, eff_root, last_prompt, state)
        return None
    prompt_sha = hashlib.sha256(" ".join(last_prompt.split()).encode("utf-8")).hexdigest()
    if (gdata := _find_verified_l0_gate(hooks_dir, conv_id, prompt_sha, repo_root=eff_root)) is not None:
        _handle_verified_l0_gate(gdata, eff_root, conv_id, prompt_sha, state)
        return None
    return _record_l0_enforcement(state, prompt_sha, epoch)
