# -*- coding: utf-8 -*-
# [ROLE]: Safe UTF-8 subprocess runner, isolated NVMe pytest launcher, and Grid TIA CLI facade.
"""
Esecutore sicuro di sottoprocessi e gestore stream UTF-8 per NK Hub Generation 1.0.0-Generation.
Inietta -u nei comandi Python, supporta pytest NVMe detached, Grid TIA e tree-kill su timeout.
"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union


_SD = os.path.dirname(os.path.realpath(__file__))
_PD = os.path.dirname(_SD)
_GD = os.path.dirname(_PD)
_PROD_SD = (
    os.path.join(_GD, "scripts")
    if os.path.basename(_PD) == ".staging"
    else (
        os.path.join(os.path.dirname(os.path.dirname(_GD)), "scripts")
        if os.path.basename(_GD) == "lanes" and os.path.basename(os.path.dirname(_GD)) == ".staging"
        else _SD
    )
)
if _PROD_SD not in sys.path and os.path.isdir(_PROD_SD):
    sys.path.insert(0, _PROD_SD)

from _boot import boot_facade, resolve_prod_scripts_dir as _boot_resolve_prod_scripts_dir  # noqa: E402


def _resolve_prod_scripts_dir(script_dir: Path) -> Path:
    """Delega a _boot.resolve_prod_scripts_dir la risoluzione scripts/ di produzione."""
    _, prod_dir, _ = _boot_resolve_prod_scripts_dir(str(script_dir / "platform_runner.py"))
    return Path(prod_dir)


def _ensure_nk_common_paths() -> None:
    """Configura sys.path e __path__ delegando interamente a _boot.boot_facade."""
    boot_facade(__file__, pkg="platform_runner")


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
    if name in (
        "load_manifest",
        "load_grid_manifest",
        "map_script_to_grid",
        "select_grid_targets",
        "audit_grid_caps",
    ):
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
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_win32_detached_flags(),
                timeout=2.0,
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
    cmd: Union[str, Sequence[str]],
    cwd: Optional[Union[str, Path]] = None,
    timeout: Optional[float] = None,
    capture: bool = True,
    env: Optional[Dict[str, str]] = None,
    use_shell: bool = False,
    replace_env: bool = False,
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
            _build_shell_command_target(normalized_cmd)
            if effective_shell
            else _prepare_argv_no_shell(normalized_cmd, run_env)
        )
        proc = subprocess.Popen(
            popen_target,
            cwd=cwd_str,
            stdin=subprocess.DEVNULL,
            stdout=stdout_pipe,
            stderr=stderr_pipe,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=run_env,
            shell=effective_shell,
            creationflags=_win32_detached_flags(),
        )
        stdout_str, stderr_str = proc.communicate(timeout=timeout)
        return (
            proc.returncode if proc.returncode is not None else 0,
            stdout_str or "",
            stderr_str or "",
        )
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
        out_str, err_str = (
            _decode_stream_output(exc.stdout or rem_out),
            _decode_stream_output(exc.stderr or rem_err),
        )
        timeout_msg = f"[TIMEOUT] Command timed out after {timeout} seconds: {exc}"
        return (-1, out_str, f"{err_str}\n{timeout_msg}".strip() if err_str else timeout_msg)
    except FileNotFoundError as exc:
        return (127, "", f"[FILE_NOT_FOUND] {exc}")
    except Exception as exc:
        return (1, "", f"[EXECUTION_ERROR] {type(exc).__name__}: {exc}")


def _split_extra_pytest_args(raw_extra: Optional[str]) -> Tuple[str, ...]:
    if not raw_extra:
        return ("-q", "--tb=short")
    return tuple(
        t[1:-1] if len(t) >= 2 and t[0] == t[-1] and t[0] in ('"', "'") else t
        for t in shlex.split(raw_extra, posix=(os.name != "nt"))
    )


def _run_pytest_isolated_cli(args: object) -> int:
    """Delega l'esecuzione pytest isolata su NVMe al runner detached con Grid TIA e cache."""
    _ensure_nk_common_paths()
    from _internal.nk_common import resolve_facade_workspace_root
    from _internal.nk_common.isolated_test_runner import run_detached_pytest
    from _internal.platform_runner import run_pytest_isolated_with_cache

    default_ws = Path(resolve_facade_workspace_root(__file__))
    ws_arg = getattr(args, "workspace_root", None)
    ws_root = Path(ws_arg).resolve() if ws_arg else default_ws
    extra_args = _split_extra_pytest_args(getattr(args, "pytest_args", None))
    targets_tup, grid_plan = _resolve_grid_isolated_targets(args, ws_root, extra_args)
    res = run_pytest_isolated_with_cache(
        args, ws_root, targets_tup, extra_args, run_detached_pytest
    )
    if grid_plan is not None:
        res["grid_plan"] = grid_plan
    if getattr(args, "json", False):
        sys.stdout.write(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    else:
        desel = res.get("deselected", 0)
        sys.stdout.write(
            f"[NK-PYTEST-ISO] status={res['status']} passed={res['passed']} "
            f"failed={res['failed']} errors={res['errors']} skipped={res['skipped']} "
            f"deselected={desel} duration_s={res['duration_s']} log={res['log_file']}\n"
        )
        if not res["success"] and res.get("tail"):
            sys.stdout.write(str(res["tail"]) + "\n")
    sys.stdout.flush()
    return int(res.get("exit_code", 1))


def _dispatch_submode_cli(args: Any) -> Optional[int]:
    has_cleanup = getattr(args, "cleanup_dev_servers", False) or getattr(args, "lease_op", None)
    if args.pytest_isolated:
        try:
            return _run_pytest_isolated_cli(args)
        finally:
            if has_cleanup:
                with contextlib.redirect_stdout(
                    sys.stderr if getattr(args, "json", False) else sys.stdout
                ):
                    run_cleanup_dev_servers_cli(args)
    if has_cleanup:
        return run_cleanup_dev_servers_cli(args)
    if (
        getattr(args, "grid_select", False)
        or getattr(args, "check_grid_caps", False)
        or getattr(args, "from_staging", False)
        or (getattr(args, "changed", None) is not None and not args.cmd)
    ):
        _ensure_nk_common_paths()
        from _internal.nk_common import resolve_facade_workspace_root

        return run_grid_selector_cli(args, Path(resolve_facade_workspace_root(__file__)))
    return None


def _cleanup_overlay_mirror_parent(mirror_parent: Path, rmtree_fn: Any) -> None:
    from _internal.nk_common.io import is_reparse_entry

    if not is_reparse_entry(mirror_parent) and not mirror_parent.is_symlink():
        rmtree_fn(mirror_parent)


def _run_command_cli(args: Any, parser: Any) -> int:
    if not args.cmd:
        parser.error("--cmd e' obbligatorio quando --pytest-isolated non e' attivo.")
    if args.overlay_staging:
        _ensure_nk_common_paths()
        from _internal.nk_common.isolated_test_runner import mirror_workspace_to_nvme, safe_rmtree

        ws_root = Path(args.workspace_root or args.cwd or ".").resolve()
        mirror_dir = mirror_workspace_to_nvme(
            ws_root,
            prefix="nk_cmd_iso_",
            apply_overlay=True,
            mirror_siblings=False,
            lane_id=args.lane_id,
        )
        ov_env = {
            "PYTHONPATH": os.pathsep.join(
                [str(mirror_dir)]
                + ([os.environ["PYTHONPATH"]] if os.environ.get("PYTHONPATH") else [])
            )
        }
        try:
            rc, stdout, stderr = safe_subprocess_run(
                cmd=args.cmd,
                cwd=mirror_dir,
                timeout=args.timeout,
                capture=not args.no_capture,
                env=ov_env,
            )
        finally:
            _cleanup_overlay_mirror_parent(mirror_dir.parent, safe_rmtree)
    else:
        rc, stdout, stderr = safe_subprocess_run(
            cmd=args.cmd, cwd=args.cwd, timeout=args.timeout, capture=not args.no_capture
        )
    if stdout:
        sys.stdout.write(stdout if stdout.endswith("\n") else stdout + "\n")
        sys.stdout.flush()
    if stderr:
        sys.stderr.write(stderr if stderr.endswith("\n") else stderr + "\n")
        sys.stderr.flush()
    return rc


def main(argv: Optional[Sequence[str]] = None) -> int:
    """
    Interfaccia CLI per l'esecuzione protetta di comandi, pytest NVMe isolati, cleanup e Grid TIA.
    """
    reconfigure_streams()
    parser = _build_cli_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if (sub_rc := _dispatch_submode_cli(args)) is not None:
        return sub_rc
    return _run_command_cli(args, parser)


if __name__ == "__main__":
    sys.exit(main())
