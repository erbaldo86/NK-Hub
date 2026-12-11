# -*- coding: utf-8 -*-
"""
Esecutore sicuro di sottoprocessi e gestore stream UTF-8 per NK Hub Generation 1.0.0-Generation.
Inietta -u nei comandi Python, supporta pytest NVMe detached, Grid TIA e tree-kill su timeout.
"""

from __future__ import annotations

import json, os, shlex, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union


def _prepend_pkg_overlay(pkg_obj: object, stg_p: str) -> None:
    pkg_obj.__path__ = [stg_p] + [p for p in getattr(pkg_obj, "__path__", ()) if os.path.normcase(p) != os.path.normcase(stg_p)]


def _evict_prod_nkc_cache(stg_nkc: str) -> None:
    if not os.path.isfile(os.path.join(stg_nkc, "__init__.py")):
        return
    cached = sys.modules.get("_internal.nk_common")
    c_file = os.path.normcase(os.path.realpath(getattr(cached, "__file__", "") or "")) if cached is not None else ""
    if cached is not None and not c_file.startswith(os.path.normcase(os.path.realpath(stg_nkc)) + os.sep):
        for mod_k in [k for k in list(sys.modules) if k == "_internal.nk_common" or k.startswith("_internal.nk_common.")]:
            sys.modules.pop(mod_k, None)


def _prepend_stg_pkg_paths(script_dir: Path) -> None:
    """Prepone i path staged a __path__ di _internal e _internal.nk_common senza duplicati."""
    import _internal as _stg_int

    _prepend_pkg_overlay(_stg_int, str(script_dir / "_internal"))
    _evict_prod_nkc_cache(str(script_dir / "_internal/nk_common"))
    import _internal.nk_common as _stg_nkc

    _prepend_pkg_overlay(_stg_nkc, str(script_dir / "_internal/nk_common"))


def _resolve_prod_scripts_dir(script_dir: Path) -> Path:
    """Risolve la directory scripts/ di produzione a partire dal facade corrente."""
    parent_dir = script_dir.parent
    grand_dir = parent_dir.parent
    great_dir = grand_dir.parent
    if parent_dir.name == ".staging":
        return grand_dir / "scripts"
    if grand_dir.name == "lanes" and great_dir.name == ".staging":
        return great_dir.parent / "scripts"
    return script_dir


def _ensure_nk_common_paths() -> None:
    """Configura sys.path e __path__ per risolvere _internal.nk_common da .staging/."""
    script_dir = Path(os.path.realpath(__file__)).parent
    prod_scripts = _resolve_prod_scripts_dir(script_dir)
    for cand in ((prod_scripts,) if script_dir == prod_scripts else (prod_scripts, script_dir)):
        cand_s = str(cand)
        if cand.is_dir() and cand_s not in sys.path:
            sys.path.insert(0, cand_s)
    if script_dir != prod_scripts and (script_dir / "_internal" / "nk_common").is_dir():
        _prepend_stg_pkg_paths(script_dir)
    from _internal.nk_common import init_nk_facade

    init_nk_facade(__file__, pkg="platform_runner")


_ensure_nk_common_paths()

from _internal.platform_runner import (  # noqa: E402, F401
    _BATCH_ARG_METACHARS,
    _UNQUOTED_SHELL_METACHARS,
    _build_cli_parser,
    _build_shell_command_target,
    _build_subprocess_env,
    _decode_stream_output,
    _normalize_python_command,
    _prepare_argv_no_shell,
    _resolve_grid_isolated_targets,
    _tokenize_command_no_shell,
    run_cleanup_dev_servers_cli,
    run_grid_selector_cli,
)

__all__ = (
    "_BATCH_ARG_METACHARS",
    "_UNQUOTED_SHELL_METACHARS",
    "_build_cli_parser",
    "_build_shell_command_target",
    "_build_subprocess_env",
    "_decode_stream_output",
    "_ensure_nk_common_paths",
    "_kill_process_tree_sync",
    "_normalize_python_command",
    "_prepare_argv_no_shell",
    "_prepend_stg_pkg_paths",
    "_resolve_grid_isolated_targets",
    "_resolve_prod_scripts_dir",
    "_run_pytest_isolated_cli",
    "_tokenize_command_no_shell",
    "_win32_detached_flags",
    "main",
    "reconfigure_streams",
    "run_cleanup_dev_servers_cli",
    "run_grid_selector_cli",
    "safe_subprocess_run",
)


def __getattr__(name: str) -> Any:
    if name in ("load_manifest", "load_grid_manifest", "map_script_to_grid", "select_grid_targets", "audit_grid_caps"):
        _ensure_nk_common_paths()
        from _internal.nk_common import grid_tia as _gt

        return _gt.load_grid_manifest if name == "load_manifest" else getattr(_gt, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _win32_detached_flags() -> int:
    """Restituisce i flag Win32 per isolare il sottoprocesso da conhost.exe."""
    if sys.platform != "win32":
        return 0
    try:
        _ensure_nk_common_paths()
        from _internal.nk_common.isolated_test_runner import WIN32_DETACHED_FLAGS
        return int(WIN32_DETACHED_FLAGS)
    except ImportError:
        return 0x00000200 | 0x08000000


def reconfigure_streams() -> None:
    """Configura sys.stdout, sys.stderr e sys.stdin con codifica UTF-8 sicura."""
    _ensure_nk_common_paths()
    from _internal.nk_common.paths import reconfigure_streams as _nk_reconfigure
    _nk_reconfigure(include_stdin=True)


def _kill_process_tree_sync(pid: int) -> None:
    """Termina ricorsivamente il processo indicato e tutti i suoi figli."""
    if pid <= 0:
        return
    if sys.platform == "win32":
        import subprocess
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=_win32_detached_flags(), timeout=2.0,
            )
        except Exception:
            pass
    try:
        import psutil
    except ImportError:
        psutil = None
    if psutil is not None:
        try:
            parent = psutil.Process(pid)
            for child in parent.children(recursive=True):
                try:
                    child.kill()
                except Exception:
                    pass
            parent.kill()
        except Exception:
            pass


def safe_subprocess_run(
    cmd: Union[str, Sequence[str]], cwd: Optional[Union[str, Path]] = None, timeout: Optional[float] = None,
    capture: bool = True, env: Optional[Dict[str, str]] = None, use_shell: bool = False, replace_env: bool = False,
) -> Tuple[int, str, str]:
    """Esegue un sottoprocesso con codifica UTF-8, modalita unbuffered e tree-kill su timeout."""
    import subprocess
    reconfigure_streams()
    run_env = _build_subprocess_env(env, replace_env)
    normalized_cmd = _normalize_python_command(cmd)
    cwd_str = str(cwd) if cwd is not None else None
    effective_shell = bool(use_shell)
    stdout_pipe = subprocess.PIPE if capture else None
    stderr_pipe = subprocess.PIPE if capture else None
    proc: Optional[subprocess.Popen[str]] = None
    try:
        popen_target: Union[str, List[str]] = (
            _build_shell_command_target(normalized_cmd) if effective_shell else _prepare_argv_no_shell(normalized_cmd, run_env)
        )
        proc = subprocess.Popen(
            popen_target, cwd=cwd_str, stdin=subprocess.DEVNULL, stdout=stdout_pipe, stderr=stderr_pipe,
            text=True, encoding="utf-8", errors="replace", env=run_env, shell=effective_shell, creationflags=_win32_detached_flags(),
        )
        stdout_str, stderr_str = proc.communicate(timeout=timeout)
        return (proc.returncode if proc.returncode is not None else 0, stdout_str or "", stderr_str or "")
    except subprocess.TimeoutExpired as exc:
        if proc is not None and proc.pid:
            _kill_process_tree_sync(proc.pid)
            try:
                proc.kill()
            except Exception:
                pass
            try:
                rem_out, rem_err = proc.communicate(timeout=1.0)
            except Exception:
                rem_out, rem_err = "", ""
        else:
            rem_out, rem_err = "", ""
        out_str, err_str = _decode_stream_output(exc.stdout or rem_out), _decode_stream_output(exc.stderr or rem_err)
        timeout_msg = f"[TIMEOUT] Command timed out after {timeout} seconds: {exc}"
        return (-1, out_str, f"{err_str}\n{timeout_msg}".strip() if err_str else timeout_msg)
    except FileNotFoundError as exc:
        return (127, "", f"[FILE_NOT_FOUND] {exc}")
    except Exception as exc:
        return (1, "", f"[EXECUTION_ERROR] {type(exc).__name__}: {exc}")


def _run_pytest_isolated_cli(args: object) -> int:
    """Delega l'esecuzione pytest isolata su NVMe al runner detached con supporto Grid TIA e cache."""
    _ensure_nk_common_paths()
    from _internal.nk_common import resolve_facade_workspace_root
    from _internal.nk_common.isolated_test_runner import run_detached_pytest
    from _internal.platform_runner import run_pytest_isolated_with_cache
    default_ws = Path(resolve_facade_workspace_root(__file__))
    ws_arg = getattr(args, "workspace_root", None)
    ws_root = Path(ws_arg).resolve() if ws_arg else default_ws
    raw_extra = getattr(args, "pytest_args", None)
    extra_args = tuple(shlex.split(raw_extra)) if raw_extra else ("-q", "--tb=short")
    targets_tup, grid_plan = _resolve_grid_isolated_targets(args, ws_root, extra_args)
    res = run_pytest_isolated_with_cache(args, ws_root, targets_tup, extra_args, run_detached_pytest)
    if grid_plan is not None:
        res["grid_plan"] = grid_plan
    if getattr(args, "json", False):
        sys.stdout.write(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write(
            f"[NK-PYTEST-ISO] status={res['status']} passed={res['passed']} failed={res['failed']} "
            f"errors={res['errors']} skipped={res['skipped']} deselected={res.get('deselected', 0)} "
            f"duration_s={res['duration_s']} log={res['log_file']}\n"
        )
        if not res["success"] and res.get("tail"):
            sys.stdout.write(str(res["tail"]) + "\n")
    sys.stdout.flush()
    return int(res.get("exit_code", 1))


def _dispatch_submode_cli(args: Any) -> Optional[int]:
    if args.pytest_isolated:
        return _run_pytest_isolated_cli(args)
    if getattr(args, "cleanup_dev_servers", False) or getattr(args, "lease_op", None):
        return run_cleanup_dev_servers_cli(args)
    if getattr(args, "grid_select", False) or getattr(args, "check_grid_caps", False) or getattr(args, "from_staging", False) or (getattr(args, "changed", None) is not None and not args.cmd):
        _ensure_nk_common_paths()
        from _internal.nk_common import resolve_facade_workspace_root

        return run_grid_selector_cli(args, Path(resolve_facade_workspace_root(__file__)))
    return None


def _run_command_cli(args: Any, parser: Any) -> int:
    if not args.cmd:
        parser.error("--cmd e' obbligatorio quando --pytest-isolated non e' attivo.")
    if args.overlay_staging:
        _ensure_nk_common_paths()
        from _internal.nk_common.isolated_test_runner import mirror_workspace_to_nvme, safe_rmtree
        ws_root = Path(args.workspace_root or args.cwd or ".").resolve()
        mirror_dir = mirror_workspace_to_nvme(ws_root, prefix="nk_cmd_iso_", apply_overlay=True, mirror_siblings=False, lane_id=args.lane_id)
        ov_env = {"PYTHONPATH": os.pathsep.join([str(mirror_dir)] + ([os.environ["PYTHONPATH"]] if os.environ.get("PYTHONPATH") else []))}
        try:
            rc, stdout, stderr = safe_subprocess_run(cmd=args.cmd, cwd=mirror_dir, timeout=args.timeout, capture=not args.no_capture, env=ov_env)
        finally:
            safe_rmtree(mirror_dir.parent)
    else:
        rc, stdout, stderr = safe_subprocess_run(cmd=args.cmd, cwd=args.cwd, timeout=args.timeout, capture=not args.no_capture)
    if stdout:
        sys.stdout.write(stdout if stdout.endswith("\n") else stdout + "\n")
        sys.stdout.flush()
    if stderr:
        sys.stderr.write(stderr if stderr.endswith("\n") else stderr + "\n")
        sys.stderr.flush()
    return rc


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Interfaccia CLI per l'esecuzione protetta di comandi, pytest NVMe isolati, cleanup e Grid TIA."""
    reconfigure_streams()
    parser = _build_cli_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if (sub_rc := _dispatch_submode_cli(args)) is not None:
        return sub_rc
    return _run_command_cli(args, parser)


if __name__ == "__main__":
    sys.exit(main())
