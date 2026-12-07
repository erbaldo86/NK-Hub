"""Spawn Z2 background, controllo mutex/WAL e gate L0 one-shot (pure stdlib)."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from _internal.nk_acs_fastguard.anchor_reader import (  # noqa: F401
    _allow_anchor_turn, _apply_anchor_rec, _extract_latest_promo, _find_promo_ms,
    _parse_anchor_iso_ts, _parse_promo_rec, _read_anchor_meta, _read_tail_8k, _read_tail_bytes,
    _scan_anchor_candidate, _scan_root_anchors,
)
from _internal.nk_acs_fastguard.constants import (
    _ERROR_ACCESS_DENIED, _SCRIPT_DIR, _SUBPROCESS_DETACHED, _SYNCHRONIZE,
    _WAL_ACTIVE_AGE_SEC, _WORKSPACE_ROOT, _Z2_COOLDOWN_SEC, _fg_attr, _get_k32,
    _is_safe_file, _warn_stderr,
)
from _internal.nk_acs_fastguard.z2_and_l0_helpers import (  # noqa: F401
    _CONFIRMED_FSM_STATES, _CONFIRM_L0_PHRASES_CACHE, _PENDING_FSM_STATES, _ZW_TRANS,
    _apply_confirm_gate_grant, _call_issue_host_grant, _confirm_l0_phrases,
    _find_prev_non_confirm_sha_in_chunk, _find_verified_l0_gate, _gate_file_matches,
    _handle_verified_l0_gate, _is_user_l0_confirmation, _issue_grant_once,
    _load_verified_l0_gate, _maybe_grant_on_confirm_turn, _read_prev_non_confirm_sha,
    _record_l0_enforcement, _scan_prev_non_confirm_sha_progressive, _should_skip_grant_reissue,
    strip_zero_width_chars, write_signed_l0_gate,
)
from _internal.nk_common.constants import DEFAULT_MILESTONE_ID, ONBOARDING_TRIGGERS  # noqa: F401
from _internal.nk_common.io import atomic_write_json  # noqa: F401
from _internal.nk_common.paths import iter_hooks_temp_dir_candidates  # noqa: F401
from _internal.nk_common.staging_manifest import is_reparse_entry  # noqa: F401
from _internal.nk_common.wal_scope import has_scoped_active_wal

_L0_NAMES = frozenset(("_is_l0_exempt_fast", "_read_last_user_prompt", "_extract_user_from_line", "_strip_xml_wrapper_fast", "_PURE_L0_EXEMPT", "_validate_handoff_exempt_fast", "_extract_user_raw_text", "is_compact_resume_prompt"))


def _l0_mod() -> Any:
    from _internal.nk_acs_fastguard import l0_exempt_rules as m
    return m


def _aq_mod() -> Any:
    from _internal.nk_common import autonomous_queue as m
    return m


def _lr_mod() -> Any:
    from _internal.nk_common import lane_registry as m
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


def maybe_issue_host_session_grant(repo_root: Optional[Union[str, Path]], conv_id: str, prompt_sha: str, *, key_path: Optional[Union[str, Path]] = None, l0_brief_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    return _aq_mod().maybe_issue_host_session_grant(repo_root, conv_id, prompt_sha, key_path=key_path, l0_brief_id=l0_brief_id)


def record_deferred_z2_latch(repo_root: Union[str, Path], tp_path: str, conv_id: str, milestone_id: str, turn_val: int, script_path: str, *, key_path: Optional[Union[str, Path]] = None) -> Path:
    return _aq_mod().record_deferred_z2_latch(repo_root, tp_path, conv_id, milestone_id, turn_val, script_path, key_path=key_path)


def sign_l0_gate_payload(record: Mapping[str, Any], *, repo_root: Optional[Union[str, Path]] = None, conv_id: Optional[str] = None, key_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    return _aq_mod().sign_l0_gate_payload(record, repo_root=repo_root, conv_id=conv_id, key_path=key_path)


def verify_l0_gate_hmac(gdata: Mapping[str, Any], conv_id: str = "", repo_root: Optional[Union[str, Path]] = None, *, key_path: Optional[Union[str, Path]] = None) -> bool:
    return _aq_mod().verify_l0_gate_hmac(gdata, conv_id=conv_id, repo_root=repo_root, key_path=key_path)


def _has_valid_conv_roots(roots: Sequence[str], conv_id: str) -> bool:
    return bool(roots and conv_id and not conv_id.startswith("default_"))


def maybe_pause_queue_for_compact(roots: Sequence[str], conv_id: str, reason: str = "z3_context_saturation") -> bool:
    """Sospende la coda autonoma in PAUSED_COMPACT se attualmente RUNNING (fail-safe)."""
    if not _has_valid_conv_roots(roots, conv_id):
        return False
    try:
        aq = _aq_mod()
        st = aq.load_queue_state(roots[0], conv_id)
        if isinstance(st, dict) and st.get("status") == "RUNNING":
            aq.pause_queue_compact(roots[0], reason=reason)
            return True
    except (AttributeError, ImportError, OSError, ValueError, TypeError, TimeoutError):
        return False
    return False


def _refresh_lanes_for_roots(roots: Sequence[str], conv_id: str) -> None:
    """Rinnova il lease delle lane owner/parent iterando su tutte le root distinte."""
    for r in dict.fromkeys(roots):
        if not r:
            continue
        try:
            _lr_mod().refresh_owner_lanes_lease(r, conv_id)
        except (AttributeError, ImportError, OSError, ValueError, TypeError, PermissionError, TimeoutError):
            _warn_stderr("lane_lease_refresh_failed", f"conv_id={conv_id} root={r}")


def _can_resume_on_compact(roots: Sequence[str], conv_id: str, epoch_advanced: bool, is_z3_active: bool) -> bool:
    return _has_valid_conv_roots(roots, conv_id) and not (is_z3_active and not epoch_advanced)


def maybe_resume_queue_and_lanes_on_compact(
    roots: Sequence[str], conv_id: str, last_prompt: str, *, epoch_advanced: bool, is_z3_active: bool = False,
) -> bool:
    """Rinnova i lease lane su compaction/ripresa e riprende la coda da PAUSED_COMPACT."""
    if not _can_resume_on_compact(roots, conv_id, epoch_advanced, is_z3_active):
        return False
    wants_resume = bool(_l0_mod().is_compact_resume_prompt(last_prompt))
    if epoch_advanced or wants_resume:
        _refresh_lanes_for_roots(roots, conv_id)
    if not wants_resume:
        return False
    try:
        aq = _aq_mod()
        st = aq.load_queue_state(roots[0], conv_id)
        if isinstance(st, dict) and st.get("status") == "PAUSED_COMPACT":
            aq.resume_queue_compact(roots[0])
            return True
    except (AttributeError, ImportError, OSError, ValueError, TypeError, TimeoutError):
        return False
    return False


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
    base_args = ["--project-root", roots[0], "--transcript", tp_path, "--conversation-id", conv_id, f"{_opt}milestone-id", milestone_id]
    mode_args = [f"{_opt}compact-checkpoint", *base_args] if turn_val == 0 else [f"{_opt}auto-checkpoint", *base_args, f"{_opt}turn", str(turn_val)]
    cmd = [sys.executable, "-I", "-B", "-u", handoff_script, *mode_args]
    try:
        if sys.platform == "win32":
            subprocess.Popen(cmd, cwd=spawn_cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, creationflags=_SUBPROCESS_DETACHED)
        else:
            subprocess.Popen(cmd, cwd=spawn_cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)
        state["z2_last_spawn_ts"], state["z2_last_spawn_epoch"] = now, epoch
    except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        _warn_stderr("z2_spawn_failed", f"conv_id={conv_id} reason={exc}")


def _check_l0_gate_one_shot(tp_path: str, conv_id: str, hooks_dir: Optional[str], state: Dict[str, Any], epoch: int, root: Optional[str] = None, *, last_prompt: Optional[str] = None) -> Optional[str]:
    """Verifica presenza HMAC L0 gate per l'ultimo prompt utente e gestisce grant L0 confermati."""
    l0m = _l0_mod()
    eff_prompt = l0m._read_last_user_prompt(tp_path) if last_prompt is None else last_prompt
    if not hooks_dir or not tp_path or not eff_prompt:
        return None
    eff_root = root or str(_fg_attr("_WORKSPACE_ROOT", _WORKSPACE_ROOT))
    if l0m._is_l0_exempt_fast(eff_prompt):
        _maybe_grant_on_confirm_turn(tp_path, hooks_dir, conv_id, eff_root, eff_prompt, state)
        return None
    prompt_sha = hashlib.sha256(" ".join(eff_prompt.split()).encode("utf-8")).hexdigest()
    if (gdata := _find_verified_l0_gate(hooks_dir, conv_id, prompt_sha, repo_root=eff_root)) is not None:
        _handle_verified_l0_gate(gdata, eff_root, conv_id, prompt_sha, state)
        return None
    return _record_l0_enforcement(state, prompt_sha, epoch)
