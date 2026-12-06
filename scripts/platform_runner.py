# -*- coding: utf-8 -*-
"""
Esecutore sicuro di sottoprocessi e gestore stream UTF-8 per NK Hub Generation 1.0.0-Generation.
Inietta -u nei comandi Python, supporta pytest NVMe detached, Grid TIA e tree-kill su timeout.
"""

from __future__ import annotations

import json, os, re, shlex, sys  # noqa: F401
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union


def _prepend_stg_pkg_paths(script_dir: Path) -> None:
    """Prepone i path staged a __path__ di _internal e _internal.nk_common senza duplicati."""
    import _internal as _stg_int, _internal.nk_common as _stg_nkc
    for pkg_obj, rel in ((_stg_int, "_internal"), (_stg_nkc, "_internal/nk_common")):
        stg_p = str(script_dir / rel)
        cur_p = list(getattr(pkg_obj, "__path__", ()))
        pkg_obj.__path__ = [stg_p] + [p for p in cur_p if os.path.normcase(p) != os.path.normcase(stg_p)]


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
    from _internal.nk_common.facade_boot import init_nk_facade

    init_nk_facade(__file__, pkg="platform_runner")


_ensure_nk_common_paths()

from _internal.platform_runner.facade_helpers import (  # noqa: E402, F401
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
)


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
    from _internal.nk_common.facade_boot import resolve_facade_workspace_root
    from _internal.nk_common.isolated_test_runner import run_detached_pytest
    from _internal.platform_runner_cache import run_pytest_isolated_with_cache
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


def main() -> int:
    """Interfaccia CLI per l'esecuzione protetta di comandi e pytest NVMe isolati."""
    reconfigure_streams()
    parser = _build_cli_parser()
    args = parser.parse_args()
    if args.pytest_isolated:
        return _run_pytest_isolated_cli(args)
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


if __name__ == "__main__":
    sys.exit(main())
