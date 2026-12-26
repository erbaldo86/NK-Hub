"""Facciata interna, costanti Win32, guardie FE node_modules, modelli Pydantic lazy, report e CLI
pure-stdlib per dast_sandbox_runner.
"""

from __future__ import annotations

import asyncio
import json
import pkgutil
import re
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common import (
    register_facade_ref,
    resolve_registered_facade_attr,
)
from _internal.nk_common.io import atomic_write_json, is_reparse_entry
from _internal.nk_common.isolated_test_runner import win32_detached_flags  # noqa: F401

from .cli_dispatch import (
    _attach_optional_overlay_args,  # noqa: F401
    _build_cli_parser,
    _build_overlay_call_kwargs,  # noqa: F401
    _compose_sandbox_pythonpath,
    _is_reusable_sast_payload,  # noqa: F401
    _maybe_save_overlay_tracking_report,  # noqa: F401
    _mount_script_into_overlay,
    _prepare_verify_holdout_args,
    _resolve_hub_repo_root,
    _resolve_script_staging_dir,
    _run_overlay_cli,
    _save_compact_poc_report,
    classify_poc_outcome,
)
from .win32_types import (
    CREATE_SUSPENDED,  # noqa: F401
    DAST_MAX_OUTPUT_BYTES,  # noqa: F401
    INVALID_HANDLE_VALUE,  # noqa: F401
    IO_COUNTERS,  # noqa: F401
    JOB_OBJECT_LIMIT_ACTIVE_PROCESS,  # noqa: F401
    JOB_OBJECT_LIMIT_JOB_MEMORY,  # noqa: F401
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,  # noqa: F401
    JOBOBJECT_BASIC_LIMIT_INFORMATION,  # noqa: F401
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION,  # noqa: F401
    PROCESS_MEMORY_COUNTERS,  # noqa: F401
    PROCESS_QUERY_INFORMATION,  # noqa: F401
    PROCESS_SET_QUOTA,  # noqa: F401
    PROCESS_TERMINATE,  # noqa: F401
    PROCESS_VM_READ,  # noqa: F401
    PROCESSENTRY32,  # noqa: F401
    RESUME_THREAD_ERROR,  # noqa: F401
    TH32CS_SNAPPROCESS,  # noqa: F401
    TH32CS_SNAPTHREAD,  # noqa: F401
    THREAD_SUSPEND_RESUME,  # noqa: F401
    THREADENTRY32,  # noqa: F401
    JobObjectExtendedLimitInformation,  # noqa: F401
    _BLOCKED_ENV_KEYS,  # noqa: F401
    _BUILDER_STRIP_PATHS,
    _HARNESS_ERR_RE,  # noqa: F401
    _RSSMonitorState,  # noqa: F401
    _SENSITIVE_ENV_TOKENS,  # noqa: F401
)

__path__ = pkgutil.extend_path(__path__, __name__)

_FACADE_MOD_NAMES: List[str] = ["dast_sandbox_runner", "scripts.dast_sandbox_runner"]
_FACADE_REFS: List[Any] = []


def register_facade_module(mod_name: str) -> None:
    """Registra il nome modulo e il riferimento facciata delegando a facade_boot."""
    if mod_name and mod_name not in _FACADE_MOD_NAMES:
        _FACADE_MOD_NAMES.insert(0, mod_name)
    if mod_name:
        register_facade_ref(_FACADE_REFS, sys.modules.get(mod_name))


def _facade_attr(name: str, default: Any) -> Any:
    """Delega la risoluzione facciata a nk_common.facade_boot.resolve_registered_facade_attr."""
    return resolve_registered_facade_attr(_FACADE_MOD_NAMES, name, default, registry=_FACADE_REFS)


_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "SandboxConfig": ("_internal.dast_sandbox_runner.sandbox_fs", "SandboxConfig"),
    "CoverageTraceItem": ("_internal.dast_sandbox_runner.sandbox_fs", "CoverageTraceItem"),
    "SandboxTelemetryReport": (
        "_internal.dast_sandbox_runner.sandbox_fs",
        "SandboxTelemetryReport",
    ),
    "build_playwright_c6_launch_config": (
        "_internal.dast_sandbox_runner.sandbox_fs",
        "build_playwright_c6_launch_config",
    ),
    "configure_playwright_c6_context": (
        "_internal.dast_sandbox_runner.sandbox_fs",
        "configure_playwright_c6_context",
    ),
    "is_loopback_pinned_url": (
        "_internal.dast_sandbox_runner.sandbox_fs",
        "is_loopback_pinned_url",
    ),
    "run_playwright_c6_probe": (
        "_internal.dast_sandbox_runner.playwright_c6_runner",
        "run_playwright_c6_probe",
    ),
}


def __getattr__(name: str) -> Any:
    if name in _LAZY_EXPORT_MAP:
        import importlib

        mod_name, attr_name = _LAZY_EXPORT_MAP[name]
        val = getattr(importlib.import_module(mod_name), attr_name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


_MUTATING_PKG_ACTIONS: Dict[str, Tuple[str, ...]] = {
    "npm": (
        "install",
        "i",
        "ci",
        "update",
        "up",
        "un",
        "uninstall",
        "remove",
        "rm",
        "unlink",
        "prune",
        "add",
        "link",
        "rebuild",
        "dedupe",
        "ddp",
    ),
    "yarn": ("install", "add", "remove", "unlink", "upgrade", "up", "link"),
    "pnpm": ("install", "i", "add", "remove", "rm", "unlink", "prune", "update", "up", "link"),
    "bun": ("install", "i", "add", "remove", "rm", "update", "link"),
}
_PKG_WRAPPERS = frozenset(("npx", "pnpx", "bunx", "corepack"))
_WRAPPER_VALUE_FLAGS = frozenset(
    (
        "-p",
        "--package",
        "--shell",
        "--prefix",
        "--cwd",
        "--dir",
        "--config",
        "--registry",
        "--cache",
        "--workspace",
        "-w",
        "--userconfig",
        "--globalconfig",
        "--filter",
    )
)
_WRAPPER_EXEC_FLAGS = frozenset(("-c", "--call"))
_SHELL_WRAPPERS = frozenset(("cmd", "powershell", "pwsh", "sh", "bash"))
_PKG_VALUE_FLAGS = frozenset(
    (
        "--prefix",
        "-c",
        "--cwd",
        "--dir",
        "--config",
        "--registry",
        "--cache",
        "--workspace",
        "-w",
        "--userconfig",
        "--globalconfig",
        "--filter",
    )
)
_SAFE_SCRIPT_VERBS = frozenset(("run", "run-script", "test", "t", "exec", "x"))
_FS_MUTATION_VERBS = frozenset(
    (
        "rm",
        "rmdir",
        "rd",
        "del",
        "erase",
        "unlink",
        "mv",
        "move",
        "ren",
        "rename",
        "remove-item",
        "move-item",
        "rename-item",
    )
)
_SHELL_CHAIN_OPS = frozenset(("&&", "||", ";", "&", "|"))
_SHELL_NODE_MUTATION_RE = re.compile(
    r"\b(?:rm|rmdir|rd|del|erase|unlink|remove-item|move-item|rename-item|new-item|set-content|out-file|chmod|chown|truncate|rmsync|rmdirsync|unlinksync|writefilesync|mkdirsync)\b",
    re.IGNORECASE,
)
_NODE_EVAL_FLAGS = frozenset(("-e", "--eval", "-p", "--print"))
_NODE_MUTATING_CODE_RE = re.compile(
    r"\b(?:rm|rmdir|unlink|write|writefile|mkdir|rename|copy|copyfile|cp|chmod|chown|truncate|append|appendfile|createwritestream|exec|execfile|spawn|install|uninstall|remove|prune)(?:sync)?\b",
    re.IGNORECASE,
)
_INLINE_PKG_MUT_RE = re.compile(
    r"\b(?:npm\s+(?:install|i|ci|update|up|un|uninstall|remove|rm|unlink|prune|add|link|rebuild|dedupe|ddp|audit\s+fix)|(?:yarn|pnpm|bun)\s+(?:install|i|add|remove|rm|unlink|prune|update|up|upgrade|link))\b",
    re.IGNORECASE,
)


def _split_shell_quote_aware(seg: str) -> List[str]:
    tokens, buf, quote, i, n = [], [], None, 0, len(seg)
    while i < n:
        ch = seg[i]
        if quote is not None:
            if ch == "\\" and i + 1 < n and seg[i + 1] == quote:
                buf.extend((ch, seg[i + 1]))
                i += 2
                continue
            if ch == quote:
                quote = None
            buf.append(ch)
        elif ch in ('"', "'"):
            quote = ch
            buf.append(ch)
        elif ch.isspace():
            if buf:
                tokens.append("".join(buf))
                buf.clear()
        else:
            buf.append(ch)
        i += 1
    if buf:
        tokens.append("".join(buf))
    return [tok.strip("\"'") for tok in tokens if tok.strip("\"'")]


def _split_shell_chain_quote_aware(cmd: str) -> List[str]:
    segs, buf, quote, i, n = [], [], None, 0, len(cmd)
    while i < n:
        ch = cmd[i]
        if quote is not None:
            if ch == "\\" and i + 1 < n and cmd[i + 1] == quote:
                buf.extend((ch, cmd[i + 1]))
                i += 2
                continue
            if ch == quote:
                quote = None
            buf.append(ch)
            i += 1
            continue
        if ch in ('"', "'"):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if cmd[i : i + 2] in ("&&", "||") or ch in (";", "&", "|"):
            if seg := "".join(buf).strip():
                segs.append(seg)
            buf.clear()
            i += 2 if cmd[i : i + 2] in ("&&", "||") else 1
            continue
        buf.append(ch)
        i += 1
    if seg := "".join(buf).strip():
        segs.append(seg)
    return segs


def _split_cmd_sequence_ops(cmd: Sequence[str]) -> List[List[str]]:
    segs, cur = [], []
    for tok in map(str, cmd):
        if tok.strip() in _SHELL_CHAIN_OPS:
            if cur:
                segs.append(cur)
                cur = []
        else:
            cur.append(tok)
    return [*segs, cur] if cur else segs


def _is_shell_switch_flag(arg: str) -> bool:
    return arg.startswith("-") or (
        len(arg) == 2
        and arg[0] == "/"
        and arg[1].lower() in ("c", "k", "q", "s", "d", "u", "a", "r")
    )


def _split_cmd_tokens(seg: Union[str, Sequence[str]]) -> List[str]:
    return (
        _split_shell_quote_aware(seg)
        if isinstance(seg, str)
        else [str(tok).strip("\"'") for tok in seg if str(tok).strip("\"'")]
    )


def _norm_bin_name(tok: str) -> str:
    base = tok.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return base[:-4] if base.endswith((".exe", ".cmd", ".bat")) else base


def _collect_pkg_positionals(rest: Sequence[str]) -> List[str]:
    positionals, skip_next = [], False
    for raw in rest:
        if skip_next:
            skip_next = False
            continue
        low = raw.lower()
        if low == "--":
            break
        if low.startswith("-"):
            if "=" not in low and low in _PKG_VALUE_FLAGS:
                skip_next = True
            continue
        positionals.append(low)
    return positionals


def _skip_pkg_wrappers(toks: Sequence[str]) -> int:
    idx = 0
    while idx < len(toks) and _norm_bin_name(toks[idx]) in _PKG_WRAPPERS:
        idx += 1
        while idx < len(toks) and toks[idx].startswith("-"):
            raw_tok, flag = toks[idx], toks[idx].lower()
            if flag == "--":
                idx += 1
                break
            if "=" in flag:
                fn, eq_v = raw_tok.split("=", 1)
                if fn.lower() in _WRAPPER_EXEC_FLAGS:
                    assert_no_node_modules_mutation_cmd(eq_v.strip("\"'"))
                idx += 1
            elif flag in _WRAPPER_EXEC_FLAGS:
                if idx + 1 < len(toks):
                    assert_no_node_modules_mutation_cmd(toks[idx + 1].strip("\"'"))
                idx += 2
            else:
                idx += 2 if flag in _WRAPPER_VALUE_FLAGS else 1
    return idx


def _assert_shell_payload_safe(rest: Sequence[str], raw_str: str) -> None:
    joined_low = " ".join(rest).lower()
    if any(t.lower() in ("-enc", "-encodedcommand", "-ec") for t in rest):
        raise ValueError(f"NODE_MODULES_MUTATION_FORBIDDEN: shell encoded command ({raw_str})")
    if "node_modules" in joined_low and (
        _SHELL_NODE_MUTATION_RE.search(joined_low) or ">" in joined_low
    ):
        raise ValueError(
            f"NODE_MODULES_MUTATION_FORBIDDEN: shell node_modules mutation ({raw_str})"
        )


def _check_shell_wrapper(rest: Sequence[str], raw_str: str) -> None:
    _assert_shell_payload_safe(rest, raw_str)
    non_flags = [a for a in rest if not _is_shell_switch_flag(a)]
    if len(non_flags) > 1:
        assert_no_node_modules_mutation_cmd(" ".join(non_flags))
    for arg in non_flags:
        assert_no_node_modules_mutation_cmd(arg)


def _scan_node_inline_text(chunk: str, raw_str: str) -> None:
    if "node_modules" in chunk.lower() and _NODE_MUTATING_CODE_RE.search(chunk):
        raise ValueError(f"NODE_MODULES_MUTATION_FORBIDDEN: node inline mutation ({raw_str})")
    if _INLINE_PKG_MUT_RE.search(chunk):
        raise ValueError(f"NODE_MODULES_MUTATION_FORBIDDEN: node inline pkg mutation ({raw_str})")


def _check_node_inline_cmd(rest: Sequence[str], raw_str: str) -> None:
    inline_chunks: List[str] = []
    for i, tok in enumerate(rest):
        low = tok.lower()
        if low in _NODE_EVAL_FLAGS and i + 1 < len(rest):
            inline_chunks.append(rest[i + 1])
        elif low.startswith(("-e=", "-p=", "--eval=", "--print=")):
            inline_chunks.append(tok.split("=", 1)[1].strip("\"'"))
    if not inline_chunks:
        return
    joined = " ".join(inline_chunks)
    for sub_seg in _split_shell_chain_quote_aware(joined) or [joined]:
        _scan_node_inline_text(sub_seg, raw_str)
    _scan_node_inline_text(joined, raw_str)
    assert_no_node_modules_mutation_cmd(joined)


def _check_pkg_manager_mutation(verb: str, tail: Sequence[str], raw_str: str) -> None:
    pos = _collect_pkg_positionals(tail)
    if verb == "yarn" and not pos:
        raise ValueError(f"NODE_MODULES_MUTATION_FORBIDDEN: bare yarn install ({raw_str})")
    if verb == "npm" and len(pos) >= 2 and pos[0] == "audit" and "fix" in pos[1:]:
        raise ValueError(f"NODE_MODULES_MUTATION_FORBIDDEN: npm audit fix ({raw_str})")
    if pos and pos[0] not in _SAFE_SCRIPT_VERBS:
        if (bad := next((a for a in pos if a in _MUTATING_PKG_ACTIONS[verb]), None)) is not None:
            raise ValueError(f"NODE_MODULES_MUTATION_FORBIDDEN: {verb} {bad} ({raw_str})")
    if pos and pos[0] in ("exec", "x"):
        after = tail[tail.index("--") + 1 :] if "--" in tail else list(pos[1:])
        _check_segment_node_mutation(after, raw_str)


def _check_segment_node_mutation(seg: Union[str, Sequence[str]], raw_str: str) -> None:
    toks = _split_cmd_tokens(seg)
    if not toks or (idx := _skip_pkg_wrappers(toks)) >= len(toks):
        return
    verb, tail = _norm_bin_name(toks[idx]), toks[idx + 1 :]
    if verb in _SHELL_WRAPPERS:
        _check_shell_wrapper(tail, raw_str)
    elif verb == "node":
        _check_node_inline_cmd(tail, raw_str)
    elif verb in _FS_MUTATION_VERBS and "node_modules" in " ".join(tail).lower():
        raise ValueError(f"NODE_MODULES_MUTATION_FORBIDDEN: {verb} node_modules ({raw_str})")
    elif verb in _MUTATING_PKG_ACTIONS:
        _check_pkg_manager_mutation(verb, tail, raw_str)


def assert_no_node_modules_mutation_cmd(cmd: Union[str, Sequence[str]]) -> None:
    """Vieta comandi npm/yarn/pnpm/bun/shell/node che mutano node_modules condivisi."""
    raw_str = cmd if isinstance(cmd, str) else " ".join(str(x) for x in cmd)
    segments: Sequence[Union[str, Sequence[str]]] = (
        _split_shell_chain_quote_aware(cmd)
        if isinstance(cmd, str)
        else _split_cmd_sequence_ops([str(x) for x in cmd])
    )
    for seg in segments:
        _check_segment_node_mutation(seg, raw_str)


def _resolve_explicit_report_path(explicit_output: Path | str) -> Optional[Path]:
    raw_str = str(explicit_output).strip()
    if not raw_str:
        return None
    out_p = Path(raw_str)
    return (
        (out_p / f"dast_report_{uuid.uuid4().hex[:8]}.json")
        if ((out_p.exists() and out_p.is_dir()) or raw_str.endswith(("/", "\\")))
        else out_p
    )


def resolve_dast_report_path(
    target_dir: Path | str = "",
    explicit_output: Optional[Path | str] = None,
    *,
    repo_root: Optional[Path | str] = None,
    lane_id: Optional[str] = None,
) -> Path:
    """Risolve il percorso report DAST isolato per repo_root/lane_id o dast_report_<uuid8>.json."""
    if (
        explicit_output is not None
        and (resolved_exp := _resolve_explicit_report_path(explicit_output)) is not None
    ):
        return resolved_exp
    has_target = bool(target_dir and str(target_dir).strip())
    if has_target and repo_root is None and lane_id is None:
        return Path(target_dir) / f"dast_report_{uuid.uuid4().hex[:8]}.json"
    from .staging_overlay import resolve_dast_lane_report_path

    return resolve_dast_lane_report_path(
        Path(target_dir) if has_target else (Path(tempfile.gettempdir()) / "nk_diagnostics"),
        lane_id,
        repo_root=repo_root,
    )


def write_atomic_dast_report(
    payload: Dict[str, Any],
    target_dir: Path | str = "",
    explicit_output: Optional[Path | str] = None,
    *,
    repo_root: Optional[Path | str] = None,
    lane_id: Optional[str] = None,
) -> Path:
    """Scrive atomicamente il report JSON DAST prevenendo collisioni concorrenti."""
    final_path = resolve_dast_report_path(
        target_dir, explicit_output=explicit_output, repo_root=repo_root, lane_id=lane_id
    )
    if is_reparse_entry(final_path) or is_reparse_entry(final_path.parent):
        raise OSError(f"Reparse point vietato su report DAST: {final_path}")
    ok, err_msg = _facade_attr("atomic_write_json", atomic_write_json)(
        final_path, payload, indent=2, ensure_ascii=False
    )
    if not ok:
        raise OSError(f"Scrittura report DAST fallita su {final_path}: {err_msg}")
    return final_path


def _run_script_cli(args: Any, sys_mod: Any, asyncio_mod: Any, write_rep_fn: Any) -> int:
    from .e2e_pytest_helpers import DASTSandboxRunner
    from .sandbox_fs import (
        ShadowSandbox,
        _strip_builder_holdouts_from_sandbox,
        copy_script_package_context,
    )
    from .staging_overlay import prepare_staging_overlay

    src_script = Path(args.script).resolve()
    if not src_script.is_file():
        sys_mod.stderr.write(f"Script non trovato: {src_script}\n")
        return 1
    norm_prof = args.profile.strip().lower()
    overlay_root = Path(args.overlay_staging).resolve() if args.overlay_staging else None
    if overlay_root is not None and not overlay_root.is_dir():
        err_msg = f"Root overlay non trovata: {overlay_root}"
        print(
            json.dumps(
                {"status": "FAIL", "passed": False, "outcome": "HARNESS_ERROR", "error": err_msg},
                indent=2,
            )
        ) if args.json else sys_mod.stderr.write(f"[FAIL] {err_msg}\n")
        return 1
    stg_dir = _resolve_script_staging_dir(overlay_root, args)
    sandbox_cls, cfg_cls, runner_cls = (
        _facade_attr("ShadowSandbox", ShadowSandbox),
        _facade_attr("SandboxConfig", __getattr__("SandboxConfig")),
        _facade_attr("DASTSandboxRunner", DASTSandboxRunner),
    )
    strip_fn, overlay_prep_fn, copy_pkg_fn = (
        _facade_attr("_strip_builder_holdouts_from_sandbox", _strip_builder_holdouts_from_sandbox),
        _facade_attr("prepare_staging_overlay", prepare_staging_overlay),
        _facade_attr("copy_script_package_context", copy_script_package_context),
    )

    async def _run() -> Tuple[Any, int, str]:
        with sandbox_cls() as sb:
            ov_count = 0
            if overlay_root is not None and stg_dir is not None:
                ov_files, _, _ = overlay_prep_fn(overlay_root, stg_dir, sb, norm_prof)
                ov_count = len(ov_files)
                target_rel, py_roots = _mount_script_into_overlay(
                    sb,
                    src_script,
                    overlay_root,
                    stg_dir,
                    norm_prof,
                    copy_pkg_fn,
                    _BUILDER_STRIP_PATHS,
                )
            else:
                target_rel, py_roots = copy_pkg_fn(sb, src_script, overwrite=True)
                if norm_prof == "builder":
                    strip_fn(sb.sandbox_dir)
            py_paths = _compose_sandbox_pythonpath(
                sb.sandbox_dir, py_roots, src_script, norm_prof, overlay_root is not None
            )
            return (
                await runner_cls(
                    cfg_cls(
                        timeout_sec=float(args.timeout),
                        env_vars={"PYTHONPATH": py_paths},
                        profile=norm_prof,
                    )
                ).run_in_sandbox(
                    sb, [sys_mod.executable, target_rel], target_script_name=target_rel
                ),
                ov_count,
                target_rel,
            )

    report, ov_count, target_rel = asyncio_mod.run(_run())
    outcome = classify_poc_outcome(
        report.exit_code, report.stdout, report.stderr, report.timed_out, report.memory_exceeded
    )
    payload = {
        **report.model_dump(),
        "outcome": outcome,
        "poc_report_file": str(
            _save_compact_poc_report(
                report,
                outcome,
                src_script,
                target_rel,
                overlay_root,
                ov_count,
                norm_prof,
                write_rep_fn,
            )
        ),
    }
    if overlay_root is not None:
        payload["overlay_root"], payload["overlay_files_count"] = str(overlay_root), ov_count
    if args.output or args.report_to_tracking:
        write_rep_fn(
            payload,
            (overlay_root / "nk_tracking")
            if overlay_root is not None
            else (src_script.parent.parent / "nk_tracking"),
            explicit_output=args.output,
        )
    print(json.dumps(payload, indent=2, ensure_ascii=False)) if args.json else print(
        f"[DAST-SANDBOX] Success: {report.success} | Exit: {report.exit_code} | Outcome: {outcome}"
    )
    return 0 if report.success else 1


def _dispatch_fe_shadow_cli(args: Any) -> int:
    from .staging_overlay import run_fe_shadow_cli_command

    fe_root = Path(args.overlay_staging) if args.overlay_staging else _resolve_hub_repo_root()
    return run_fe_shadow_cli_command(
        fe_root,
        args.fe_cmd,
        getattr(args, "lane_id", None),
        timeout_sec=max(float(args.timeout), 60.0),
        as_json=bool(args.json),
        overlay_staging=bool(
            args.overlay_staging or args.staging_dir or getattr(args, "lane_id", None)
        ),
        staging_dir=Path(args.staging_dir) if args.staging_dir else None,
        use_external_cache=bool(getattr(args, "use_external_cache", True)),
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Interfaccia CLI per l'esecuzione isolata in Shadow Sandbox."""
    args = _build_cli_parser().parse_args(argv)
    from .e2e_and_audit import run_staging_shadow_verification

    sys_mod, asyncio_mod, write_rep_fn = (
        _facade_attr("sys", sys),
        _facade_attr("asyncio", asyncio),
        _facade_attr("write_atomic_dast_report", write_atomic_dast_report),
    )
    if (holdout_err := _prepare_verify_holdout_args(args, sys_mod)) is not None:
        return holdout_err
    if getattr(args, "fe_cmd", None):
        return _dispatch_fe_shadow_cli(args)
    if args.script:
        return _run_script_cli(args, sys_mod, asyncio_mod, write_rep_fn)
    if args.overlay_staging:
        return _run_overlay_cli(
            args,
            _facade_attr("run_staging_shadow_verification", run_staging_shadow_verification),
            write_rep_fn,
        )
    _build_cli_parser().print_help()
    return 0
