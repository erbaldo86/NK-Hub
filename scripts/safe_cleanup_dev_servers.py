#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Utilita di bonifica dei server di sviluppo per NK Hub Generation 1.0.0-Generation.
Modulo: scripts/safe_cleanup_dev_servers.py.
@domain_id: DOM-03
Termina solo i processi server del workspace target o NK_External_Projects e protegge il PID attivo.
"""

from __future__ import annotations

import importlib
import os as _os
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

__nk_domain__: str = "DOM-03"
__nk_role__: str = "facade"
__nk_facade__: str = "safe_cleanup_dev_servers"

_CLI_FLAGS: Tuple[str, ...] = (
    "--dry-run",
    "--json",
    "--lane-id",
    "--lease-op",
    "--pid",
    "--ports",
    "--strict-scope",
    "--workspace-root",
)

_SCRIPT_DIR = _os.path.dirname(_os.path.realpath(__file__))
_PARENT_DIR = _os.path.dirname(_SCRIPT_DIR)
_GRAND_DIR = _os.path.dirname(_PARENT_DIR)
_GREAT_DIR = _os.path.dirname(_GRAND_DIR)
if _os.path.basename(_PARENT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = _os.path.join(_GRAND_DIR, "scripts")
elif _os.path.basename(_GRAND_DIR) == "lanes" and _os.path.basename(_GREAT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = _os.path.join(_os.path.dirname(_GREAT_DIR), "scripts")
else:
    _PROD_SCRIPTS_DIR = _SCRIPT_DIR
_PATH_CANDS = (_PROD_SCRIPTS_DIR,) if _SCRIPT_DIR == _PROD_SCRIPTS_DIR else (_PROD_SCRIPTS_DIR, _SCRIPT_DIR)
for _cand_dir in _PATH_CANDS:
    if _cand_dir and _cand_dir not in sys.path and _os.path.isdir(_cand_dir):
        sys.path.insert(0, _cand_dir)
_STG_INT_DIR = _os.path.join(_SCRIPT_DIR, "_internal")
_STG_NKC_DIR = _os.path.join(_STG_INT_DIR, "nk_common")
if _SCRIPT_DIR != _PROD_SCRIPTS_DIR and _os.path.isdir(_STG_NKC_DIR):
    import _internal as _stg_int, _internal.nk_common as _stg_nkc

    for _pkg_obj, _stg_dir in ((_stg_int, _STG_INT_DIR), (_stg_nkc, _STG_NKC_DIR)):
        _cur_p = list(getattr(_pkg_obj, "__path__", ()))
        _pkg_obj.__path__ = [_stg_dir] + [p for p in _cur_p if _os.path.normcase(p) != _os.path.normcase(_stg_dir)]

from _internal.nk_common.facade_boot import init_nk_facade, make_lazy_getattr  # noqa: E402

init_nk_facade(__file__, pkg="safe_cleanup_dev_servers")

_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "TARGET_PORTS": ("_internal.safe_cleanup_dev_servers.win32_proc", "TARGET_PORTS"),
    "PORT_SCAN_RANGE": ("_internal.safe_cleanup_dev_servers.win32_proc", "PORT_SCAN_RANGE"),
    "DEV_PROCESS_KEYWORDS": ("_internal.safe_cleanup_dev_servers.win32_proc", "DEV_PROCESS_KEYWORDS"),
    "_CIM_BATCH_CACHE": ("_internal.safe_cleanup_dev_servers.win32_proc", "_CIM_BATCH_CACHE"),
    "_HAS_PSUTIL": ("_internal.safe_cleanup_dev_servers.win32_proc", "_HAS_PSUTIL"),
    "psutil": ("_internal.safe_cleanup_dev_servers.win32_proc", "psutil"),
    "subprocess": ("_internal.safe_cleanup_dev_servers.win32_proc", "subprocess"),
    "os": ("_internal.safe_cleanup_dev_servers.win32_proc", "os"),
    "time": ("_internal.safe_cleanup_dev_servers.cleanup_cli", "time"),
    "_scripts_dir": ("_internal.safe_cleanup_dev_servers.win32_proc", "_scripts_dir"),
    "_workspace_root": ("_internal.safe_cleanup_dev_servers.win32_proc", "_workspace_root"),
    "parse_ports_arg": ("_internal.safe_cleanup_dev_servers.win32_proc", "parse_ports_arg"),
    "_is_subpath_str": ("_internal.safe_cleanup_dev_servers.win32_proc", "_is_subpath_str"),
    "_query_win32_cim_processes": ("_internal.safe_cleanup_dev_servers.win32_proc", "_query_win32_cim_processes"),
    "_matches_workspace_paths": ("_internal.safe_cleanup_dev_servers.win32_proc", "_matches_workspace_paths"),
    "is_target_workspace_process": ("_internal.safe_cleanup_dev_servers.win32_proc", "is_target_workspace_process"),
    "_scan_netstat_listening_pids": ("_internal.safe_cleanup_dev_servers.win32_proc", "_scan_netstat_listening_pids"),
    "scan_listening_port_range": ("_internal.safe_cleanup_dev_servers.cleanup_cli", "scan_listening_port_range"),
    "get_pids_listening_on_ports": ("_internal.safe_cleanup_dev_servers.cleanup_cli", "get_pids_listening_on_ports"),
    "kill_pid_tree": ("_internal.safe_cleanup_dev_servers.cleanup_cli", "kill_pid_tree"),
    "run_cleanup": ("_internal.safe_cleanup_dev_servers.cleanup_cli", "run_cleanup"),
    "_build_cli_parser": ("_internal.safe_cleanup_dev_servers.cleanup_cli", "_build_cli_parser"),
    "reconfigure_streams": ("_internal.nk_common.paths", "reconfigure_streams"),
}

_lazy_getattr = make_lazy_getattr(_LAZY_EXPORT_MAP, globals(), __name__)


def __getattr__(name: str) -> Any:
    """Risolve pigramente i simboli esportati da _internal.safe_cleanup_dev_servers."""
    return _lazy_getattr(name)


def __dir__() -> List[str]:
    """Elenca i simboli pubblici ed esportati pigramente dalla facciata."""
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Interfaccia CLI per la bonifica sicura dei server di sviluppo."""
    init_nk_facade(__file__, pkg="safe_cleanup_dev_servers")
    return importlib.import_module(
        "_internal.safe_cleanup_dev_servers.cleanup_cli"
    ).main(argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
