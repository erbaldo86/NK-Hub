#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Demone di battito asincrono e watchdog anti-blocco per NK Hub Generation 1.0.0-Generation.
Emette impulsi ogni 15s e salva dump diagnostici in %TEMP%/nk_diagnostics/ se lo step supera 45s.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

_SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
_PARENT_DIR = os.path.dirname(_SCRIPT_DIR)
_GRAND_DIR = os.path.dirname(_PARENT_DIR)
_GREAT_DIR = os.path.dirname(_GRAND_DIR)
if os.path.basename(_PARENT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(_GRAND_DIR, "scripts")
elif os.path.basename(_GRAND_DIR) == "lanes" and os.path.basename(_GREAT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(os.path.dirname(_GREAT_DIR), "scripts")
else:
    _PROD_SCRIPTS_DIR = _SCRIPT_DIR
_PATH_CANDS = (_PROD_SCRIPTS_DIR,) if _SCRIPT_DIR == _PROD_SCRIPTS_DIR else (_PROD_SCRIPTS_DIR, _SCRIPT_DIR)
for _cand_dir in _PATH_CANDS:
    if _cand_dir and _cand_dir not in sys.path and os.path.isdir(_cand_dir):
        sys.path.insert(0, _cand_dir)
_STG_INT_DIR = os.path.join(_SCRIPT_DIR, "_internal")
_STG_NKC_DIR = os.path.join(_STG_INT_DIR, "nk_common")
if _SCRIPT_DIR != _PROD_SCRIPTS_DIR and os.path.isdir(_STG_NKC_DIR):
    import _internal as _stg_int, _internal.nk_common as _stg_nkc

    for _pkg_obj, _stg_dir in ((_stg_int, _STG_INT_DIR), (_stg_nkc, _STG_NKC_DIR)):
        _cur_p = list(getattr(_pkg_obj, "__path__", ()))
        _pkg_obj.__path__ = [_stg_dir] + [p for p in _cur_p if os.path.normcase(p) != os.path.normcase(_stg_dir)]

from _internal.nk_common.facade_boot import init_nk_facade  # noqa: E402

init_nk_facade(__file__, pkg="async_heartbeat_signaler")

from _internal.nk_common.io import atomic_write_json  # noqa: E402
from _internal.nk_common.paths import reconfigure_streams  # noqa: E402

reconfigure_streams()

DEFAULT_CADENCE_SEC = 15.0
DEFAULT_WATCHDOG_SEC = 45.0
_ORIG_TIME_SLEEP = time.sleep


class AsyncHeartbeatSignaler:
    """Emette impulsi di vitalita in background e controlla il timeout di inattivita."""

    def __init__(
        self,
        step_name: str = "general_task",
        cadence_sec: float = DEFAULT_CADENCE_SEC,
        watchdog_sec: float = DEFAULT_WATCHDOG_SEC,
        telemetry_file: Optional[Path] = None,
    ) -> None:
        self.step_name = step_name
        self.cadence_sec = cadence_sec
        self.watchdog_sec = watchdog_sec
        self.running = False
        self.thread: Optional[threading.Thread] = None
        self.last_beat_time = time.time()
        self.pulse_count = 0
        self._lock = threading.Lock()
        self._stop_event = threading.Event()

        self.diag_dir = Path(tempfile.gettempdir()) / "nk_diagnostics"
        self.diag_dir.mkdir(parents=True, exist_ok=True)
        self.telemetry_file = Path(telemetry_file) if telemetry_file else (self.diag_dir / "heartbeat_stream.jsonl")

    def reset_step(self, new_step_name: str) -> None:
        """Azzera il timer di inattivita all'inizio di un nuovo step operativo."""
        with self._lock:
            self.step_name = new_step_name
            self.last_beat_time = time.time()
        self.emit_pulse(status="STEP_RESET")

    def _emit_pulse_unlocked(self, status: str) -> Dict[str, Any]:
        now = time.time()
        self.pulse_count += 1
        payload = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
            "step": self.step_name,
            "status": status,
            "pulse_index": self.pulse_count,
            "elapsed_since_last_pulse_sec": round(now - self.last_beat_time, 2),
            "pid": os.getpid(),
        }
        try:
            with open(self.telemetry_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(payload) + "\n")
        except OSError as exc:
            _ = exc
        return payload

    def _start_unlocked(self) -> None:
        if self.running:
            return
        self._stop_event.clear()
        self.running = True
        self.last_beat_time = time.time()
        self.thread = threading.Thread(target=self._run_loop, daemon=True)
        self.thread.start()

    def start(self) -> None:
        """Avvia il thread demone di monitoraggio in background."""
        with self._lock:
            self._start_unlocked()

    def stop(self) -> None:
        """Arresta il thread di heartbeat in modo pulito."""
        self.running = False
        self._stop_event.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=1.0)

    def emit_pulse(self, status: str = "ALIVE") -> Dict[str, Any]:
        """Registra un singolo impulso telemetrico sul file JSONL locale."""
        with self._lock:
            return self._emit_pulse_unlocked(status)

    def dump_diagnostics(self) -> Path:
        """Salva metadati dei thread attivi in modo atomico in %TEMP%/nk_diagnostics/."""
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        dump_path = self.diag_dir / f"diag_dump_{timestamp}_{uuid.uuid4().hex[:8]}.json"
        threads_meta: Dict[str, Any] = {}
        for thr in threading.enumerate():
            tid = thr.ident if thr.ident is not None else id(thr)
            threads_meta[str(tid)] = {
                "thread_name": thr.name,
                "daemon": bool(thr.daemon),
                "alive": bool(thr.is_alive()),
            }
        data = {
            "event": "WATCHDOG_45S_DEADLOCK_TRIGGER",
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "step": self.step_name,
            "pid": os.getpid(),
            "threads": threads_meta,
        }
        ok, err_msg = atomic_write_json(dump_path, data, indent=2, ensure_ascii=True)
        if not ok:
            raise OSError(f"Atomic diagnostics dump failed for {dump_path}: {err_msg}")
        return dump_path

    def _wait_cadence(self) -> bool:
        """Attende il battito usando Event o time.sleep se monkeypatchato."""
        if time.sleep is not _ORIG_TIME_SLEEP:
            time.sleep(self.cadence_sec)
            return not self.running
        return self._stop_event.wait(max(0.01, float(self.cadence_sec)))

    def _wait_daemon_tick(self) -> bool:
        """Attende 1s nel loop demone usando time.sleep se monkeypatchato."""
        if time.sleep is not _ORIG_TIME_SLEEP:
            time.sleep(1.0)
            return False
        return self._stop_event.wait(1.0)

    def _tick_heartbeat(self) -> None:
        now = time.time()
        with self._lock:
            inactivity = now - self.last_beat_time
        if inactivity >= self.watchdog_sec:
            dump_file = self.dump_diagnostics()
            self.emit_pulse(status=f"WATCHDOG_ALERT_DUMP:{dump_file.name}")
            with self._lock:
                self.last_beat_time = now
        else:
            self.emit_pulse(status="PULSE_OK")

    def _run_loop(self) -> None:
        """Esegue il ciclo periodico e attiva il dump se lo step supera watchdog_sec."""
        while self.running:
            if self._wait_cadence() or not self.running:
                break
            self._tick_heartbeat()


def run_standalone_test() -> int:
    """Valida il funzionamento del segnalatore e del watchdog."""
    signaler = AsyncHeartbeatSignaler(
        step_name="unit_test_pulse",
        cadence_sec=0.5,
        watchdog_sec=1.2,
    )
    signaler.start()
    time.sleep(1.6)
    signaler.reset_step("reset_phase")
    time.sleep(0.7)
    signaler.stop()

    if signaler.pulse_count < 3:
        raise RuntimeError(f"Expected >= 3 pulses, got {signaler.pulse_count}")
    print(f"Heartbeat Signaler test PASS: {signaler.pulse_count} pulses emitted.")
    return 0


def main() -> int:
    """Interfaccia CLI per il demone di battito asincrono e watchdog."""
    parser = argparse.ArgumentParser(
        description="Demone di battito asincrono e watchdog per NK Hub Generation 1.0.0-Generation"
    )
    parser.add_argument("--task-id", "--step-name", dest="task_id", type=str, default="general_task", help="Identificativo del task o step attivo")
    parser.add_argument("--interval", type=float, default=DEFAULT_CADENCE_SEC, help="Intervallo tra gli impulsi in secondi")
    parser.add_argument("--max-beats", type=int, default=None, help="Numero massimo di impulsi prima di terminare")
    parser.add_argument("--once", action="store_true", help="Emette un singolo impulso immediato e termina con codice 0")
    parser.add_argument("--test", action="store_true", help="Esegue l'autotest rapido del segnalatore")
    parser.add_argument("--json", action="store_true", help="Stampa l'impulso in formato JSON")
    args = parser.parse_args()

    if args.test:
        return run_standalone_test()

    signaler = AsyncHeartbeatSignaler(step_name=args.task_id, cadence_sec=args.interval)

    if args.once or (args.max_beats is not None and args.max_beats <= 1):
        pulse = signaler.emit_pulse(status="ALIVE")
        print(json.dumps(pulse, indent=2) if args.json else f"Heartbeat Signaler active. Pulse #{pulse['pulse_index']} emitted for '{args.task_id}'.")
        return 0

    if args.max_beats is not None and args.max_beats > 1:
        for idx in range(args.max_beats):
            pulse = signaler.emit_pulse(status="ALIVE")
            if args.json:
                print(json.dumps(pulse))
            if idx < args.max_beats - 1:
                time.sleep(max(0.01, args.interval))
        return 0

    signaler.start()
    print(f"Heartbeat Signaler active. Telemetry: {signaler.telemetry_file}")
    try:
        while not signaler._wait_daemon_tick():
            pass
    except KeyboardInterrupt:
        signaler.stop()
        print("Heartbeat stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
