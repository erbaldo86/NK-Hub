#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: NKSessionBootstrap orchestrator, Fast-Stat execution, and workspace isolation API.
"""Orchestratore NKSessionBootstrap, esecuzione Fast-Stat ed helper pubblici di modulo."""

from __future__ import annotations

import copy
import hashlib
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import _internal.nk_session_bootstrap as _fast_cache

from . import constants as _consts


def _build_cache_mem_key(self_obj: Any) -> str:
    """Costruisce _cache_mem_key canonico con repo_root, conv_id e staging_mtime."""
    raw_root = getattr(self_obj, "repo_root", self_obj.workspace_root)
    canon_root = os.path.realpath(str(raw_root)).lower().replace("/", "\\").rstrip("\\")
    conv_id = str(getattr(self_obj, "conversation_id", "") or "").strip() or "global"
    stg_mtime = self_obj._get_staging_mtime()
    return f"{canon_root}::{conv_id}::{stg_mtime:.6f}"


def _attach_handoff_verify_check(
    self_obj: Any, report: Dict[str, Any], handoff_file: Optional[Path] = None
) -> None:
    """Esegue pigramente verify_handoff_envelope_live e registra l'esito nel report."""
    from .handoff_verify import verify_handoff_envelope_live

    hub_root = getattr(
        self_obj, "hub_root", Path(_consts._get_facade_attr("HUB_ROOT", _consts.HUB_ROOT)).resolve()
    )
    project_root = getattr(self_obj, "project_root", self_obj.workspace_root)
    bound_tp = self_obj._resolve_bound_transcript_path()
    receiver_cid = str(getattr(self_obj, "conversation_id", "") or "").strip() or None
    hv_res = verify_handoff_envelope_live(
        hub_root=Path(hub_root),
        project_root=Path(project_root),
        prompt_text=self_obj.explicit_prompt,
        handoff_file=handoff_file,
        transcript_path=bound_tp,
        receiver_cid=receiver_cid,
    )
    report["checks"]["handoff_verify"] = hv_res
    report["handoff_verify"] = hv_res
    if not hv_res.get("passed", True):
        report["status"] = "FAIL"
        report["issues"].append(
            f"Handoff verify failed ({hv_res.get('status')}): {hv_res.get('reason', 'INVALID')}"
        )
    elif hv_res.get("status") == "HANDOFF_DRIFT_DETECTED":
        drifts = ", ".join(hv_res.get("drift_reasons") or ["DRIFT"])
        report["issues"].append(f"Handoff live drift detected: {drifts}")


def _finalize_bootstrap_duration(report: Dict[str, Any], start_time: float) -> None:
    duration_ms = (time.perf_counter() - start_time) * 1000
    report["duration_ms"] = round(duration_ms, 2)
    report["execution_time_ms"] = round(duration_ms, 2)


def _maybe_run_cold_temp_gc(self_obj: Any) -> None:
    """Esegue la manutenzione periodica %TEMP% solo su cold path con rate-limit 6h."""
    from .temp_gc import maybe_run_periodic_temp_gc

    maybe_run_periodic_temp_gc(self_obj.workspace_root, self_obj.temp_bootstrap_dir)


def _record_fast_pass_state(
    self_obj: Any,
    report: Dict[str, Any],
    cached_state: Optional[Dict[str, Any]],
    wal_check: Dict[str, Any],
    context_check: Dict[str, Any],
) -> None:
    """Aggiorna lo stato persistito o solo i timestamp in memoria su Fast-Pass."""
    prev_t_size = int(cached_state.get("last_transcript_size", 0)) if cached_state else 0
    prev_t_steps = int(cached_state.get("last_step_count", 0)) if cached_state else 0
    prev_prompt = (
        cached_state.get("latest_user_prompt", cached_state.get("cached_latest_user_prompt"))
        if cached_state
        else None
    )
    transcript_grew = (
        int(context_check.get("transcript_size", 0)) != prev_t_size
        or int(context_check.get("step_count", 0)) != prev_t_steps
        or self_obj._last_detected_user_prompt != prev_prompt
    )
    if (
        wal_check.get("stale_wals_purged", 0) > 0
        or wal_check.get("corrupted_wals_quarantined", 0) > 0
        or transcript_grew
    ):
        self_obj._last_root_mtime = self_obj._get_root_mtime()
        self_obj._save_state(report)
        return
    mem_key = getattr(self_obj, "_cache_mem_key", str(self_obj.workspace_root))
    lock = _consts._get_facade_attr("_BOOTSTRAP_LOCK", _consts._BOOTSTRAP_LOCK)
    with lock:
        mem_entry = self_obj._MEMORY_CACHE.get(mem_key)
        if isinstance(mem_entry, dict):
            updated = copy.deepcopy(mem_entry)
            updated["duration_ms"] = report["duration_ms"]
            updated["execution_time_ms"] = report["execution_time_ms"]
            self_obj._MEMORY_CACHE[mem_key] = updated


def _maybe_run_warm_temp_gc(self_obj: Any) -> None:
    """Esegue un GC leggero a budget stretto su warm path solo se lo stamp periodico e scaduto."""
    stamp_dir = getattr(self_obj, "temp_bootstrap_dir", None)
    ws_root = getattr(self_obj, "workspace_root", None)
    if stamp_dir is None or ws_root is None:
        return
    from .temp_gc import is_periodic_temp_gc_due, maybe_run_periodic_temp_gc

    if is_periodic_temp_gc_due(stamp_dir):
        maybe_run_periodic_temp_gc(ws_root, stamp_dir, max_items=32, time_budget_sec=0.05)


def _try_fast_pass_report(
    self_obj: Any,
    report: Dict[str, Any],
    cached_state: Optional[Dict[str, Any]],
    staging_dirty: bool,
    handoff_verify: bool,
    handoff_file: Optional[Path],
    start_time: float,
) -> Optional[Dict[str, Any]]:
    """Esegue la verifica immediata Fast-Pass (< 15 ms) riusando cached_state."""
    isolation_check = self_obj._check_root_hygiene(use_fast_cache=True, cached=cached_state)
    isolation_check["staging_dirty_warning"] = staging_dirty
    report["checks"]["project_isolation"] = isolation_check
    wal_check: Dict[str, Any] = {
        "passed": True,
        "stale_wals_purged": 0,
        "corrupted_wals_quarantined": 0,
        "status": "PASS",
    }
    if self_obj._has_actionable_wal_entries():
        wal_check = self_obj._purge_stale_wal_files(ttl_seconds=60.0)
    baseline_check = self_obj._verify_baseline(cached=cached_state)
    report["checks"]["quality_baseline"] = baseline_check
    if not (isolation_check["passed"] and baseline_check["passed"]):
        return None
    context_check = self_obj._verify_context_sentry(use_fast_cache=True, cached=cached_state)
    report["checks"]["fast_stat"] = {
        "status": "PASS",
        "details": "Fast-stat invariant verified. TTL valid (<900s).",
    }
    report["checks"]["wal_hygiene"] = wal_check
    report["checks"]["context_sentry"] = context_check
    report["checks"]["meta_prompt_gate"] = self_obj._verify_meta_prompt_gate_state(
        cached=cached_state
    )
    if context_check.get("warning"):
        report["issues"].append(context_check["warning"])
    if handoff_verify:
        _attach_handoff_verify_check(self_obj, report, handoff_file=handoff_file)
    _maybe_run_warm_temp_gc(self_obj)
    _finalize_bootstrap_duration(report, start_time)
    _record_fast_pass_state(self_obj, report, cached_state, wal_check, context_check)
    return report


def _resolve_cold_onboarding(
    self_obj: Any, report: Dict[str, Any], cached_state: Optional[Dict[str, Any]], can_fast: bool
) -> None:
    """Risolve il gate onboarding dopo Context Sentry se non gia valorizzato su fast-path."""
    if self_obj._resolved_gate_tuple is not None:
        return
    ob_bypass, _gate_mode = self_obj._resolve_onboarding_and_gate_mode(
        cached=cached_state if can_fast else None
    )
    report["onboarding_bypass"] = ob_bypass


def _try_fast_pass_with_gate(
    self_obj: Any,
    report: Dict[str, Any],
    cached_state: Optional[Dict[str, Any]],
    staging_dirty: bool,
    handoff_verify: bool,
    handoff_file: Optional[Path],
    start_time: float,
) -> Optional[Dict[str, Any]]:
    onboarding_bypass, _gate_mode = self_obj._resolve_onboarding_and_gate_mode(cached=cached_state)
    report["onboarding_bypass"] = onboarding_bypass
    return _try_fast_pass_report(
        self_obj, report, cached_state, staging_dirty, handoff_verify, handoff_file, start_time
    )


def _run_bootstrap_impl(
    self_obj: Any,
    fast_stat: bool = True,
    prompt: Optional[str] = None,
    handoff_verify: bool = False,
    handoff_file: Optional[Path] = None,
) -> Dict[str, Any]:
    """Esegue la verifica di avvio controllando prima Fast-Stat e preservando immutabilita cache."""
    start_time = time.perf_counter()
    self_obj._cached_root_mtime = None
    self_obj._cached_staging_mtime = None
    self_obj._wal_dir_exists = None
    self_obj._cached_baseline_stat = None
    self_obj._resolved_gate_tuple = None
    self_obj._prompt_scan_meta = None
    self_obj._prompt_scanned_tp = None
    if prompt is not None:
        self_obj.explicit_prompt = prompt
    os.environ["PYTHONUTF8"] = "1"
    os.environ["PYTHONIOENCODING"] = "utf-8"
    self_obj._cache_mem_key = _build_cache_mem_key(self_obj)

    cached_state = self_obj._load_fast_cache() if fast_stat else None
    can_fast = bool(fast_stat and self_obj._can_fast_pass(cached=cached_state))
    staging_dirty = self_obj._is_staging_dirty(cached=cached_state if can_fast else None)
    is_standalone = self_obj.explicit_transcript_path is None and not bool(self_obj.conversation_id)

    report: Dict[str, Any] = {
        "status": "PASS",
        "session_id": f"NK-BOOT-{int(time.time())}",
        "conversation_id": self_obj.conversation_id,
        "context_mode": "CLI_STANDALONE" if is_standalone else "ACTIVE_SESSION",
        "model_profile": self_obj.model_profile,
        "pythonutf8": os.environ.get("PYTHONUTF8", "1"),
        "fast_stat": fast_stat,
        "onboarding_bypass": "NONE",
        "staging_dirty_warning": staging_dirty,
        "checks": {},
        "issues": [],
    }
    if (
        can_fast
        and (
            fast_report := _try_fast_pass_with_gate(
                self_obj,
                report,
                cached_state,
                staging_dirty,
                handoff_verify,
                handoff_file,
                start_time,
            )
        )
        is not None
    ):
        return fast_report

    isolation_check = self_obj._check_root_hygiene(use_fast_cache=False)
    isolation_check["staging_dirty_warning"] = staging_dirty
    report["checks"]["project_isolation"] = isolation_check
    if not isolation_check["passed"]:
        report["status"] = "FAIL"
        report["issues"].append(isolation_check["details"])

    report["checks"]["wal_hygiene"] = self_obj._purge_stale_wal_files(ttl_seconds=60.0)
    cleanup_orphan_root_temp_files(self_obj, ttl_seconds=60.0)
    _maybe_run_cold_temp_gc(self_obj)

    baseline_check = self_obj._verify_baseline(cached=None)
    report["checks"]["quality_baseline"] = baseline_check
    if not baseline_check["passed"]:
        report["status"] = "FAIL"
        report["issues"].append(baseline_check["details"])

    context_check = self_obj._verify_context_sentry(use_fast_cache=fast_stat, cached=cached_state)
    report["checks"]["context_sentry"] = context_check
    _resolve_cold_onboarding(self_obj, report, cached_state, can_fast)
    report["checks"]["meta_prompt_gate"] = self_obj._verify_meta_prompt_gate_state(
        cached=cached_state
    )
    if context_check.get("warning"):
        report["issues"].append(context_check["warning"])
    if handoff_verify:
        _attach_handoff_verify_check(self_obj, report, handoff_file=handoff_file)

    _finalize_bootstrap_duration(report, start_time)
    self_obj._save_state(report)
    return report


class NKSessionBootstrap:
    """Cancello deterministico di avvio sessione con verifica Fast-Stat ottimizzata."""

    _MEMORY_CACHE: Dict[str, Dict[str, Any]] = {}

    @staticmethod
    def _resolve_hub_root_for_ws(resolved_ws: Path, fallback_hub: Path) -> Path:
        if resolved_ws.name == "NK_Hub" and (resolved_ws / "scripts").is_dir():
            return resolved_ws
        if (resolved_ws.parent.parent / "NK_Hub" / "scripts").is_dir():
            return (resolved_ws.parent.parent / "NK_Hub").resolve()
        return fallback_hub

    @staticmethod
    def _resolve_bootstrap_cache_paths(
        resolved_ws: Path, conversation_id: str
    ) -> tuple[str, Path, Path, Path]:
        ws_hash = hashlib.sha256(
            os.path.realpath(str(resolved_ws)).lower().encode("utf-8")
        ).hexdigest()[:12]
        cid_suffix = (
            f"_{hashlib.sha256(conversation_id.encode('utf-8')).hexdigest()[:8]}"
            if conversation_id
            else ""
        )
        mem_key = f"{resolved_ws}::{conversation_id or 'global'}"
        temp_dir = Path(tempfile.gettempdir()) / "nk_bootstrap"
        return (
            mem_key,
            temp_dir,
            temp_dir / f"session_bootstrap_state_{ws_hash}{cid_suffix}.json",
            temp_dir / f".bootstrap_fast_cache_{ws_hash}{cid_suffix}.json",
        )

    def __init__(
        self,
        workspace_root: Optional[Path] = None,
        conversation_id: Optional[str] = None,
        transcript_path: Optional[Path] = None,
        prompt: Optional[str] = None,
        hook_mode: bool = False,
        handoff_verify: bool = False,
        handoff_file: Optional[Path] = None,
    ):
        os.environ["PYTHONUTF8"] = "1"
        os.environ["PYTHONIOENCODING"] = "utf-8"
        _consts.reconfigure_streams()
        resolved_ws = (
            Path(workspace_root).resolve() if workspace_root else _consts._workspace_root.resolve()
        )
        if not (resolved_ws / "scripts").is_dir() and (resolved_ws / "NK_Hub" / "scripts").is_dir():
            resolved_ws = (resolved_ws / "NK_Hub").resolve()
        self.repo_root = resolved_ws
        self.workspace_root = resolved_ws
        self.project_root = resolved_ws
        self.hook_mode = bool(hook_mode)
        self.explicit_prompt = prompt
        self.handoff_verify = bool(handoff_verify)
        self.handoff_file = Path(handoff_file).resolve() if handoff_file else None
        hub_root = Path(_consts._get_facade_attr("HUB_ROOT", _consts.HUB_ROOT)).resolve()
        self.hub_root = self._resolve_hub_root_for_ws(resolved_ws, hub_root)
        self._conv_id_unspecified = conversation_id is None
        if conversation_id is not None:
            self.conversation_id = conversation_id.strip()
        else:
            raw_conv_id = os.environ.get("NK_CONVERSATION_ID", "").strip()
            if not raw_conv_id and (resolved_ws == self.hub_root or self.handoff_verify):
                raw_conv_id = self._infer_active_conversation_id(120.0)
            self.conversation_id = raw_conv_id
        self.explicit_transcript_path = Path(transcript_path).resolve() if transcript_path else None
        self.transcript_path = self.explicit_transcript_path
        (_, self.temp_bootstrap_dir, self.state_file, self.fast_cache_file) = (
            self._resolve_bootstrap_cache_paths(resolved_ws, self.conversation_id)
        )
        self.temp_bootstrap_dir.mkdir(parents=True, exist_ok=True)
        raw_prof = os.environ.get("NK_MODEL_PROFILE", "generation").strip().lower()
        self.model_profile = (
            raw_prof if raw_prof in _consts.SUPPORTED_MODEL_PROFILES else (raw_prof or "generation")
        )
        self._last_root_mtime: float = 0.0
        self._cached_root_mtime: Optional[float] = None
        self._cached_staging_mtime: Optional[float] = None
        self._wal_dir_exists: Optional[bool] = None
        self._cached_baseline_stat: Optional[tuple[Path, Any]] = None
        self._last_root_violations: List[str] = []
        self._last_detected_user_prompt: Optional[str] = None
        self._resolved_gate_tuple: Optional[tuple[str, str]] = None
        self._prompt_scan_meta: Optional[tuple[str, float, int]] = None
        self._prompt_scanned_tp: Optional[tuple[str, float, int]] = None
        self._cache_mem_key = _build_cache_mem_key(self)

    @staticmethod
    def _get_hooks_temp_dir() -> Path:
        return _consts.get_hooks_temp_dir()

    @classmethod
    def _infer_active_conversation_id(cls, max_age_seconds: float = 60.0) -> str:
        return _consts.infer_active_conversation_id(cls, max_age_seconds=max_age_seconds)

    @staticmethod
    def _is_subagent_transcript_head(head_bytes: bytes) -> bool:
        return _consts.is_subagent_transcript_head(head_bytes)

    def _get_staging_mtime(self) -> float:
        return _fast_cache.get_staging_mtime(self)

    def _is_staging_dirty(self, cached: Optional[Dict[str, Any]] = None) -> bool:
        return _fast_cache.is_staging_dirty(self, cached=cached)

    def _has_actionable_wal_entries(self) -> bool:
        from . import wal_hygiene as _wal_hygiene

        return _wal_hygiene.has_actionable_wal_entries(self)

    def _get_root_mtime(self) -> float:
        return _fast_cache.get_root_mtime(self)

    def _is_cache_entry_valid(
        self, data: Dict[str, Any], ws_key: str, now: Optional[float] = None
    ) -> bool:
        return _fast_cache.is_cache_entry_valid(self, data, ws_key, now=now)

    def _load_fast_cache(self) -> Optional[Dict[str, Any]]:
        return _fast_cache.load_fast_cache(self)

    def _resolve_bound_transcript_path(self) -> Optional[Path]:
        return _consts.resolve_bound_transcript_path(self)

    @staticmethod
    def _extract_user_prompt_from_line(line_bytes: bytes) -> Optional[str]:
        return _consts.extract_user_prompt_from_line(line_bytes)

    def _detect_latest_user_prompt(self, cached: Optional[Dict[str, Any]] = None) -> Optional[str]:
        return _consts.detect_latest_user_prompt(self, cached=cached)

    def _resolve_onboarding_and_gate_mode(
        self, cached: Optional[Dict[str, Any]] = None
    ) -> tuple[str, str]:
        return _consts.resolve_onboarding_and_gate_mode(self, cached=cached)

    def _verify_meta_prompt_gate_state(
        self, cached: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        return _consts.verify_meta_prompt_gate_state(self, cached=cached)

    def _maybe_refresh_late_conv_id(self, eff_hv: bool) -> None:
        if not eff_hv or self.conversation_id or not getattr(self, "_conv_id_unspecified", False):
            return
        if inferred := self._infer_active_conversation_id(120.0):
            self.conversation_id = inferred
            (_, self.temp_bootstrap_dir, self.state_file, self.fast_cache_file) = (
                self._resolve_bootstrap_cache_paths(self.workspace_root, self.conversation_id)
            )
            self.temp_bootstrap_dir.mkdir(parents=True, exist_ok=True)
            self._cache_mem_key = _build_cache_mem_key(self)

    def run_bootstrap(
        self,
        fast_stat: bool = True,
        prompt: Optional[str] = None,
        handoff_verify: bool = False,
        handoff_file: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """
        Esegue la verifica di avvio controllando prima Fast-Stat e preservando immutabilita cache.
        """
        eff_hv = bool(handoff_verify or self.handoff_verify)
        self._maybe_refresh_late_conv_id(eff_hv)
        eff_hf = Path(handoff_file).resolve() if handoff_file else self.handoff_file
        return _run_bootstrap_impl(
            self, fast_stat=fast_stat, prompt=prompt, handoff_verify=eff_hv, handoff_file=eff_hf
        )

    def _can_fast_pass(self, cached: Optional[Dict[str, Any]] = None) -> bool:
        return _fast_cache.can_fast_pass(self, cached=cached)

    def _has_root_file_pollution_quick(self, is_hub_root: bool) -> bool:
        return _fast_cache.has_root_file_pollution_quick(self, is_hub_root)

    def _check_root_hygiene(
        self, use_fast_cache: bool = False, cached: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        return _fast_cache.check_root_hygiene(self, use_fast_cache=use_fast_cache, cached=cached)

    @staticmethod
    def _try_acquire_2pc_mutex_nonblocking(root: Optional[Path] = None) -> Optional[int]:
        from . import wal_hygiene as _wal_hygiene

        return _wal_hygiene.try_acquire_2pc_mutex_nonblocking(root=root)

    @staticmethod
    def _release_2pc_mutex(handle: Optional[int]) -> None:
        from . import wal_hygiene as _wal_hygiene

        _wal_hygiene.release_2pc_mutex(handle)

    @staticmethod
    def _inspect_wal_state(wal_file: Path) -> str:
        from . import wal_hygiene as _wal_hygiene

        return _wal_hygiene.inspect_wal_state(wal_file)

    def _quarantine_corrupted_wal(self, wal_file: Path) -> Optional[Path]:
        from . import wal_hygiene as _wal_hygiene

        return _wal_hygiene.quarantine_corrupted_wal(self, wal_file)

    def _purge_stale_wal_files(self, ttl_seconds: float = 60.0) -> Dict[str, Any]:
        from . import wal_hygiene as _wal_hygiene

        return _wal_hygiene.purge_stale_wal_files(self, ttl_seconds=ttl_seconds)

    def _verify_baseline(self, cached: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        from . import preflight_ssot as _ssot

        return _ssot.verify_baseline(self, cached=cached)

    def _find_recent_transcript(
        self, brain_dir: Path, max_age_seconds: float = 120.0
    ) -> Optional[Path]:
        from . import resilience_tail as _resilience_tail

        return _resilience_tail.find_recent_transcript(
            self, brain_dir, max_age_seconds=max_age_seconds
        )

    @staticmethod
    def _has_compaction_candidate_bytes(buf: bytes) -> bool:
        return _consts.has_compaction_candidate_bytes(buf)

    @classmethod
    def _count_post_compaction_binary(cls, transcript_file: Path, t_size: int) -> tuple[int, int]:
        return _consts.count_post_compaction_binary(transcript_file, t_size)

    def _fast_tail_estimate(
        self,
        transcript_file: Path,
        t_size: int,
        cached: Optional[Dict[str, Any]],
        sentry: Any = None,
    ) -> Dict[str, Any]:
        from . import resilience_tail as _resilience_tail

        return _resilience_tail.fast_tail_estimate(
            self, transcript_file, t_size, cached, sentry=sentry
        )

    def _verify_context_sentry(
        self, use_fast_cache: bool = False, cached: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        from . import resilience_tail as _resilience_tail

        return _resilience_tail.verify_context_sentry(
            self, use_fast_cache=use_fast_cache, cached=cached
        )

    @staticmethod
    def _atomic_write_json(target_path: Path, serialized: str) -> None:
        _fast_cache.atomic_write_json(target_path, serialized)

    def _save_state(self, report: Dict[str, Any]) -> None:
        _fast_cache.save_state(self, report)


def run_bootstrap(
    workspace_root: Optional[Path] = None,
    transcript_path: Optional[Path] = None,
    conversation_id: Optional[str] = None,
    fast_stat: bool = True,
    prompt: Optional[str] = None,
    handoff_verify: bool = False,
    handoff_file: Optional[Path] = None,
) -> Dict[str, Any]:
    """Funzione helper di modulo per eseguire il bootstrap Fast-Stat."""
    ws = Path(workspace_root).resolve() if workspace_root else None
    tp = Path(transcript_path).resolve() if transcript_path else None
    hf = Path(handoff_file).resolve() if handoff_file else None
    return NKSessionBootstrap(
        workspace_root=ws,
        conversation_id=conversation_id,
        transcript_path=tp,
        prompt=prompt,
        handoff_verify=handoff_verify,
        handoff_file=hf,
    ).run_bootstrap(
        fast_stat=fast_stat, prompt=prompt, handoff_verify=handoff_verify, handoff_file=hf
    )


def verify_fast_stat_invariant(
    workspace_root: Optional[Path] = None, conversation_id: Optional[str] = None
) -> Dict[str, Any]:
    """Funzione helper di modulo per verificare l'invariante Fast-Stat."""
    ws = Path(workspace_root).resolve() if workspace_root else None
    boot = NKSessionBootstrap(workspace_root=ws, conversation_id=conversation_id)
    cached = boot._load_fast_cache()
    return {
        "passed": True,
        "fast_pass_eligible": boot._can_fast_pass(cached=cached),
        "ttl_seconds": _consts._get_facade_attr(
            "FAST_CACHE_TTL_SECONDS", _consts.FAST_CACHE_TTL_SECONDS
        ),
        "details": "Fast-stat invariant verified. TTL valid (<900s).",
    }


def verify_project_isolation(workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """Funzione helper di modulo per verificare l'isolamento della root."""
    ws = Path(workspace_root).resolve() if workspace_root else None
    return NKSessionBootstrap(workspace_root=ws)._check_root_hygiene(use_fast_cache=False)


def enforce_wal_hygiene(
    workspace_root: Optional[Path] = None, ttl_seconds: float = 60.0
) -> Dict[str, Any]:
    """Funzione helper di modulo per bonificare i file WAL scaduti e isolare i corrotti."""
    ws = Path(workspace_root).resolve() if workspace_root else None
    return NKSessionBootstrap(workspace_root=ws)._purge_stale_wal_files(ttl_seconds=ttl_seconds)


def cleanup_orphan_root_temp_files(self_obj: Any, ttl_seconds: float = 60.0) -> int:
    """Delega a _fast_cache.cleanup_orphan_root_temp_files preservando la firma pubblica."""
    return _fast_cache.cleanup_orphan_root_temp_files(self_obj, ttl_seconds=ttl_seconds)


__all__ = [
    "NKSessionBootstrap",
    "cleanup_orphan_root_temp_files",
    "enforce_wal_hygiene",
    "run_bootstrap",
    "verify_fast_stat_invariant",
    "verify_project_isolation",
]
