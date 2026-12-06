# -*- coding: utf-8 -*-
"""
Sonda deterministica delle capacita dell'ambiente per NK Hub Generation 1.0.0-Generation.
Separa i moduli core dell'Hub dai moduli opzionali mantenendo invariato total_probed (GT-09).
"""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import importlib.util
import json
import locale
import os
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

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

from _internal.nk_common.facade_boot import init_nk_facade, resolve_facade_workspace_root  # noqa: E402

_workspace_root = Path(resolve_facade_workspace_root(__file__))
if str(_workspace_root) not in sys.path:
    sys.path.insert(0, str(_workspace_root))
init_nk_facade(__file__, pkg="env_capability_probe")

from _internal.nk_common.io import atomic_write_json  # noqa: E402
from _internal.nk_common.paths import reconfigure_streams  # noqa: E402

STANDARD_MODULES_TO_PROBE: List[str] = [
    "sqlite3", "json", "csv", "re", "asyncio", "pathlib", "typing",
]

THIRD_PARTY_MODULES_TO_PROBE: List[str] = [
    "fastapi", "pydantic", "pytest", "pytest-cov", "pytest-asyncio",
    "uvicorn", "httpx", "psutil", "pywin32", "sqlalchemy",
]

CORE_HUB_MODULES: List[str] = [
    "pydantic", "psutil", "pytest", "pytest-cov", "pytest-asyncio",
]

OPTIONAL_APP_MODULES: List[str] = [
    "fastapi", "uvicorn", "httpx", "pywin32", "sqlalchemy",
]

_IMPORT_ALIAS_MAP: Dict[str, str] = {
    "pywin32": "win32api",
    "pytest-cov": "pytest_cov",
    "pytest-asyncio": "pytest_asyncio",
}


def check_module_availability(module_name: str) -> Dict[str, Any]:
    """Verifica la disponibilita, la versione e il percorso di un modulo Python."""
    cleaned_name = module_name.strip()
    result: Dict[str, Any] = {
        "module": cleaned_name,
        "available": False,
        "version": None,
        "location": None,
        "error": None,
    }
    target_import = _IMPORT_ALIAS_MAP.get(cleaned_name.lower(), cleaned_name)

    try:
        spec = importlib.util.find_spec(target_import)
    except Exception as exc:
        result["error"] = str(exc)
        return result

    if spec is None:
        try:
            ver = importlib.metadata.version(cleaned_name)
            result["available"] = True
            result["version"] = ver
            result["location"] = "site-packages (package metadata)"
            return result
        except Exception:
            return result

    result["available"] = True
    result["location"] = getattr(spec, "origin", None) or "built-in / namespace"

    version: Optional[str] = None
    try:
        version = importlib.metadata.version(cleaned_name)
    except Exception:
        pass

    if version is None:
        try:
            mod = sys.modules.get(target_import) or importlib.import_module(target_import)
            ver_attr = getattr(mod, "__version__", None)
            if ver_attr is not None:
                version = str(ver_attr)
        except Exception:
            pass

    stdlib_names = getattr(sys, "stdlib_module_names", set())
    if version is None and cleaned_name in stdlib_names:
        version = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"

    result["version"] = version
    return result


def probe_environment() -> Dict[str, Any]:
    """Esegue la scansione completa dell'ambiente runtime e dei moduli installati."""
    reconfigure_streams()

    python_info: Dict[str, Any] = {
        "version": sys.version,
        "version_major": sys.version_info.major,
        "version_minor": sys.version_info.minor,
        "version_micro": sys.version_info.micro,
        "releaselevel": sys.version_info.releaselevel,
        "serial": sys.version_info.serial,
        "implementation": platform.python_implementation(),
        "executable": sys.executable,
        "prefix": sys.prefix,
        "base_prefix": sys.base_prefix,
        "is_64bit": sys.maxsize > (2**32),
    }

    sys_low = platform.system().lower()
    os_info: Dict[str, Any] = {
        "system": platform.system(),
        "release": platform.release(),
        "version": platform.version(),
        "platform": platform.platform(),
        "name": os.name,
        "is_windows": sys_low == "windows",
        "is_linux": sys_low == "linux",
        "is_darwin": sys_low == "darwin",
    }

    encoding_info: Dict[str, Any] = {
        "default_encoding": sys.getdefaultencoding(),
        "filesystem_encoding": sys.getfilesystemencoding(),
        "preferred_encoding": locale.getpreferredencoding(False),
        "stdout_encoding": getattr(sys.stdout, "encoding", None),
        "stderr_encoding": getattr(sys.stderr, "encoding", None),
        "stdin_encoding": getattr(sys.stdin, "encoding", None),
    }

    cpu_info: Dict[str, Any] = {
        "count": os.cpu_count(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "architecture": platform.architecture()[0],
    }

    std_modules_map = {m: check_module_availability(m) for m in STANDARD_MODULES_TO_PROBE}
    third_party_map = {m: check_module_availability(m) for m in THIRD_PARTY_MODULES_TO_PROBE}
    core_hub_map = {m: third_party_map.get(m, check_module_availability(m)) for m in CORE_HUB_MODULES}
    optional_app_map = {m: third_party_map.get(m, check_module_availability(m)) for m in OPTIONAL_APP_MODULES}

    all_std_ok = all(info["available"] for info in std_modules_map.values())
    all_core_ok = all(info["available"] for info in core_hub_map.values())
    total_probed = len(std_modules_map) + len(third_party_map)
    total_available = sum(
        1 for m in list(std_modules_map.values()) + list(third_party_map.values()) if m["available"]
    )
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "python": python_info,
        "os": os_info,
        "encoding": encoding_info,
        "cpu": cpu_info,
        "standard_modules": std_modules_map,
        "third_party_modules": third_party_map,
        "core_hub_modules": core_hub_map,
        "optional_app_modules": optional_app_map,
        "summary": {
            "total_probed": total_probed,
            "available_count": total_available,
            "missing_count": total_probed - total_available,
            "all_standard_available": all_std_ok,
            "all_core_hub_available": all_core_ok,
            "status": "PASS" if (all_std_ok and all_core_ok) else "DEGRADED",
        },
    }


def _append_section_lines(lines: List[str], title: str, mapping: Dict[str, Any]) -> None:
    lines.extend(("-" * 80, title))
    for name, info in mapping.items():
        status = "[AVAILABLE]" if info["available"] else "[MISSING]"
        ver = f"v{info['version']}" if info["version"] else ""
        lines.append(f"  {status:12} {name:15} {ver}")


def format_human_readable(data: Dict[str, Any]) -> str:
    """Formatta i risultati della sonda in un rapporto testuale leggibile."""
    lines: List[str] = [
        "=" * 80,
        "NK HUB GENERATION: ENVIRONMENT CAPABILITY PROBE (1.0.0-Generation)",
        "=" * 80,
        f"Timestamp:   {data.get('timestamp')}",
        f"Python:      {data['python']['version'].split()[0]} ({data['python']['implementation']})",
        f"Executable:  {data['python']['executable']}",
        f"OS:          {data['os']['system']} {data['os']['release']}",
    ]
    for title, mapping in (
        ("[STANDARD LIBRARY MODULES]", data.get("standard_modules", {})),
        ("[CORE HUB MODULES]", data.get("core_hub_modules", {})),
        ("[OPTIONAL APP MODULES]", data.get("optional_app_modules", {})),
    ):
        _append_section_lines(lines, title, mapping)

    summary = data["summary"]
    lines.extend([
        "=" * 80,
        f"STATUS: {summary['status']} | Available: {summary['available_count']}/{summary['total_probed']}",
        "=" * 80,
    ])
    return "\n".join(lines)


def _export_probe_report(export_arg: str, report: Dict[str, Any], quiet: bool) -> None:
    export_path = Path(export_arg)
    ok, err_msg = atomic_write_json(export_path, report, indent=2, ensure_ascii=True)
    if not ok:
        raise OSError(f"Esportazione fallita su {export_path}: {err_msg}")
    if not quiet:
        print(f"[EXPORT] Report successfully written to: {export_path}")


def main() -> int:
    """Punto di ingresso CLI per la sonda delle capacita di ambiente."""
    reconfigure_streams()
    parser = argparse.ArgumentParser(
        description="NK Hub Generation 1.0.0-Generation Environment Capability Probe",
    )
    parser.add_argument("--json", action="store_true", help="Stampa il rapporto in formato JSON")
    parser.add_argument("--check-module", type=str, default=None, metavar="NAME", help="Verifica la disponibilita di un singolo modulo")
    parser.add_argument("--export", type=str, default=None, metavar="PATH", help="Esporta il rapporto completo nel percorso file JSON specificato")
    parser.add_argument("--strict", action="store_true", help="Restituisce codice 1 se status != PASS")

    args = parser.parse_args()

    if args.check_module:
        mod_info = check_module_availability(args.check_module)
        if args.json:
            print(json.dumps(mod_info, indent=2))
        else:
            status = "AVAILABLE" if mod_info["available"] else "NOT AVAILABLE"
            ver_str = f" (v{mod_info['version']})" if mod_info["version"] else ""
            loc_str = f" from {mod_info['location']}" if mod_info["location"] else ""
            print(f"Module '{mod_info['module']}': {status}{ver_str}{loc_str}")
        return 0 if mod_info["available"] else 1

    report = probe_environment()

    if args.export:
        _export_probe_report(args.export, report, bool(args.json))

    if args.json:
        print(json.dumps(report, indent=2))
    elif not args.export:
        print(format_human_readable(report))

    return 1 if (args.strict and report["summary"]["status"] != "PASS") else 0


if __name__ == "__main__":
    sys.exit(main())
