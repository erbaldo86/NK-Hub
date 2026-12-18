"""Facciata interna, costanti Win32, guardie FE node_modules, modelli Pydantic lazy, report e CLI pure-stdlib per dast_sandbox_runner."""

from __future__ import annotations

import argparse, asyncio, ctypes, json, os, pkgutil, re, sys, tempfile, threading, uuid
from ctypes import wintypes
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from _internal.nk_common import NK_LOCK_FILENAMES, register_facade_ref, resolve_registered_facade_attr
from _internal.nk_common.io import atomic_write_json, is_reparse_entry
from _internal.nk_common.isolated_test_runner import win32_detached_flags  # noqa: F401
from _internal.nk_common.paths import resolve_staging_dir, strip_staging_rel_parts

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


INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
CREATE_SUSPENDED, TH32CS_SNAPPROCESS, TH32CS_SNAPTHREAD, THREAD_SUSPEND_RESUME, RESUME_THREAD_ERROR = 0x00000004, 0x00000002, 0x00000004, 0x0002, 0xFFFFFFFF
PROCESS_QUERY_INFORMATION, PROCESS_VM_READ, PROCESS_SET_QUOTA, PROCESS_TERMINATE = 0x0400, 0x0010, 0x0100, 0x0001
JOB_OBJECT_LIMIT_ACTIVE_PROCESS, JOB_OBJECT_LIMIT_JOB_MEMORY, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, JobObjectExtendedLimitInformation = 0x00000008, 0x00000800, 0x00002000, 9
DAST_MAX_OUTPUT_BYTES = 2048

_BUILDER_STRIP_PATHS = tuple(f"nk_tracking/{name}" for name in NK_LOCK_FILENAMES) + (
    "nk_tracking/tensor_sessions", "nk_tracking/oracle_holdout", "nk_tracking/benchmark_suite", "tests/evals",
)
_SENSITIVE_ENV_TOKENS = ("KEY", "SECRET", "TOKEN", "PASSWORD", "PWD", "AUTH", "CREDENTIAL")
_BLOCKED_ENV_KEYS = {"NK_ALLOW_GOVERNANCE_OVERRIDE"}
_HARNESS_ERR_RE = re.compile(r"(?:^|\n)\s*(?:ModuleNotFoundError|ImportError|SyntaxError|IndentationError|TabError)(?::|\s|$)")


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount", "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong), ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class PROCESSENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_char * 260),
    ]


class THREADENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ThreadID", wintypes.DWORD),
        ("th32OwnerProcessID", wintypes.DWORD), ("tpBasePri", ctypes.c_long), ("tpDeltaPri", ctypes.c_long), ("dwFlags", wintypes.DWORD),
    ]


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
    ]


class _RSSMonitorState:
    """Stato locale protetto da lock per il campionamento RSS di una singola esecuzione."""

    def __init__(self) -> None:
        self.lock, self.peak_memory_bytes, self.last_scan_ts, self.rss_cache = threading.Lock(), 0, 0.0, {}

    def record_sample(self, rss_bytes: int) -> int:
        with self.lock:
            if rss_bytes > self.peak_memory_bytes:
                self.peak_memory_bytes = rss_bytes
            return self.peak_memory_bytes

    def get_peak(self) -> int:
        with self.lock:
            return self.peak_memory_bytes


_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "SandboxConfig": ("_internal.dast_sandbox_runner.sandbox_fs", "SandboxConfig"),
    "CoverageTraceItem": ("_internal.dast_sandbox_runner.sandbox_fs", "CoverageTraceItem"),
    "SandboxTelemetryReport": ("_internal.dast_sandbox_runner.sandbox_fs", "SandboxTelemetryReport"),
    "build_playwright_c6_launch_config": ("_internal.dast_sandbox_runner.sandbox_fs", "build_playwright_c6_launch_config"),
    "configure_playwright_c6_context": ("_internal.dast_sandbox_runner.sandbox_fs", "configure_playwright_c6_context"),
    "is_loopback_pinned_url": ("_internal.dast_sandbox_runner.sandbox_fs", "is_loopback_pinned_url"),
    "run_playwright_c6_probe": ("_internal.dast_sandbox_runner.playwright_c6_runner", "run_playwright_c6_probe"),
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
    "npm": ("install", "i", "ci", "update", "up", "un", "uninstall", "remove", "rm", "unlink", "prune", "add", "link", "rebuild", "dedupe", "ddp"),
    "yarn": ("install", "add", "remove", "unlink", "upgrade", "up", "link"),
    "pnpm": ("install", "i", "add", "remove", "rm", "unlink", "prune", "update", "up", "link"),
    "bun": ("install", "i", "add", "remove", "rm", "update", "link"),
}
_PKG_WRAPPERS = frozenset(("npx", "pnpx", "bunx", "corepack"))
_WRAPPER_VALUE_FLAGS = frozenset(("-p", "--package", "--shell", "--prefix", "--cwd", "--dir", "--config", "--registry", "--cache", "--workspace", "-w", "--userconfig", "--globalconfig", "--filter"))
_WRAPPER_EXEC_FLAGS = frozenset(("-c", "--call"))
_SHELL_WRAPPERS = frozenset(("cmd", "powershell", "pwsh", "sh", "bash"))
_PKG_VALUE_FLAGS = frozenset(("--prefix", "-c", "--cwd", "--dir", "--config", "--registry", "--cache", "--workspace", "-w", "--userconfig", "--globalconfig", "--filter"))
_SAFE_SCRIPT_VERBS = frozenset(("run", "run-script", "test", "t", "exec", "x"))
_FS_MUTATION_VERBS = frozenset(("rm", "rmdir", "rd", "del", "erase", "unlink", "mv", "move", "ren", "rename", "remove-item", "move-item", "rename-item"))
_SHELL_CHAIN_OPS = frozenset(("&&", "||", ";", "&", "|"))
_SHELL_NODE_MUTATION_RE = re.compile(r"\b(?:rm|rmdir|rd|del|erase|unlink|remove-item|move-item|rename-item|new-item|set-content|out-file|chmod|chown|truncate|rmsync|rmdirsync|unlinksync|writefilesync|mkdirsync)\b", re.IGNORECASE)
_NODE_EVAL_FLAGS = frozenset(("-e", "--eval", "-p", "--print"))
_NODE_MUTATING_CODE_RE = re.compile(r"\b(?:rm|rmdir|unlink|write|writefile|mkdir|rename|copy|copyfile|cp|chmod|chown|truncate|append|appendfile|createwritestream|exec|execfile|spawn|install|uninstall|remove|prune)(?:sync)?\b", re.IGNORECASE)
_INLINE_PKG_MUT_RE = re.compile(r"\b(?:npm\s+(?:install|i|ci|update|up|un|uninstall|remove|rm|unlink|prune|add|link|rebuild|dedupe|ddp|audit\s+fix)|(?:yarn|pnpm|bun)\s+(?:install|i|add|remove|rm|unlink|prune|update|up|upgrade|link))\b", re.IGNORECASE)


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
    return arg.startswith("-") or (len(arg) == 2 and arg[0] == "/" and arg[1].lower() in ("c", "k", "q", "s", "d", "u", "a", "r"))


def _split_cmd_tokens(seg: Union[str, Sequence[str]]) -> List[str]:
    return _split_shell_quote_aware(seg) if isinstance(seg, str) else [str(tok).strip("\"'") for tok in seg if str(tok).strip("\"'")]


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
    if "node_modules" in joined_low and (_SHELL_NODE_MUTATION_RE.search(joined_low) or ">" in joined_low):
        raise ValueError(f"NODE_MODULES_MUTATION_FORBIDDEN: shell node_modules mutation ({raw_str})")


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
    for sub_seg in (_split_shell_chain_quote_aware(joined) or [joined]):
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
        _split_shell_chain_quote_aware(cmd) if isinstance(cmd, str) else _split_cmd_sequence_ops([str(x) for x in cmd])
    )
    for seg in segments:
        _check_segment_node_mutation(seg, raw_str)


def _resolve_explicit_report_path(explicit_output: Path | str) -> Optional[Path]:
    raw_str = str(explicit_output).strip()
    if not raw_str:
        return None
    out_p = Path(raw_str)
    return (out_p / f"dast_report_{uuid.uuid4().hex[:8]}.json") if ((out_p.exists() and out_p.is_dir()) or raw_str.endswith(("/", "\\"))) else out_p


def resolve_dast_report_path(target_dir: Path | str = "", explicit_output: Optional[Path | str] = None, *, repo_root: Optional[Path | str] = None, lane_id: Optional[str] = None) -> Path:
    """Risolve il percorso report DAST isolato per repo_root/lane_id o dast_report_<uuid8>.json."""
    if explicit_output is not None and (resolved_exp := _resolve_explicit_report_path(explicit_output)) is not None:
        return resolved_exp
    has_target = bool(target_dir and str(target_dir).strip())
    if has_target and repo_root is None and lane_id is None:
        return Path(target_dir) / f"dast_report_{uuid.uuid4().hex[:8]}.json"
    from .staging_overlay import resolve_dast_lane_report_path
    return resolve_dast_lane_report_path(Path(target_dir) if has_target else (Path(tempfile.gettempdir()) / "nk_diagnostics"), lane_id, repo_root=repo_root)


def write_atomic_dast_report(payload: Dict[str, Any], target_dir: Path | str = "", explicit_output: Optional[Path | str] = None, *, repo_root: Optional[Path | str] = None, lane_id: Optional[str] = None) -> Path:
    """Scrive atomicamente il report JSON DAST prevenendo collisioni concorrenti."""
    final_path = resolve_dast_report_path(target_dir, explicit_output=explicit_output, repo_root=repo_root, lane_id=lane_id)
    if is_reparse_entry(final_path) or is_reparse_entry(final_path.parent):
        raise OSError(f"Reparse point vietato su report DAST: {final_path}")
    ok, err_msg = _facade_attr("atomic_write_json", atomic_write_json)(final_path, payload, indent=2, ensure_ascii=False)
    if not ok:
        raise OSError(f"Scrittura report DAST fallita su {final_path}: {err_msg}")
    return final_path


def _build_cli_parser() -> argparse.ArgumentParser:
    """Costruisce il parser CLI senza importare pydantic su --help."""
    parser = argparse.ArgumentParser(description="NK Hub Generation DAST Shadow Sandbox Runner")
    for fl, kw in (
        ("--script", {"type": str, "help": "Percorso dello script Python da eseguire"}),
        ("--overlay-staging", {"type": str, "default": None, "help": "Root su cui eseguire la Shadow Run"}),
        ("--staging-dir", {"type": str, "default": None, "help": "Percorso .staging/ per --overlay-staging"}),
        ("--lane-id", {"type": str, "default": None, "help": "ID lane isolata in .staging/lanes/<id>/"}),
        ("--fe-cmd", {"type": str, "default": None, "help": "Comando test FE shadow"}),
        ("--use-external-cache", {"dest": "use_external_cache", "action": "store_true", "default": True, "help": "Abilita nk_fe_cache esterna per --fe-cmd (default)"}),
        ("--no-external-cache", {"dest": "use_external_cache", "action": "store_false", "help": "Disabilita nk_fe_cache esterna per --fe-cmd"}),
        ("--profile", {"type": str, "choices": ("evaluator", "builder"), "default": "builder", "help": "Profilo sandbox"}),
        ("--verify-holdout", {"action": "store_true", "help": "Verifica fail-closed holdout (richiede evaluator)"}),
        ("--allow-governance-overlay", {"action": "store_true", "default": False, "help": "Consente overlay di governance/scripts in --verify-holdout"}),
        ("--sast-report", {"type": str, "default": None, "help": "Report SAST firmato HMAC da riusare in single-pass"}),
        ("--with-coverage", {"action": "store_true", "help": "Abilita misurazione coverage nello stesso pass pytest"}),
        ("--cov-json", {"type": str, "default": None, "help": "Percorso output JSON pytest-cov combinato"}),
        ("--browser-e2e", {"action": "store_true", "help": "Abilita probe Browser C6 Playwright headless"}),
        ("--strict-ci", {"action": "store_true", "help": "Fail-closed se qualsiasi probe richiesto risulta UNVERIFIED o TOOL_MISSING"}),
        ("--no-cache", {"action": "store_true", "help": "Disabilita lettura e scrittura evidence cache HMAC"}),
        ("--output", {"type": str, "default": None, "help": "Percorso file JSON o dir nk_tracking per report"}),
        ("--report-to-tracking", {"action": "store_true", "help": "Salva report automatico in nk_tracking/"}),
        ("--timeout", {"type": float, "default": 10.0, "help": "Timeout in secondi"}),
        ("--json", {"action": "store_true", "help": "Stampa il report in JSON"}),
    ):
        parser.add_argument(fl, **kw)
    return parser


def _resolve_hub_repo_root() -> Path:
    scripts_dir = Path(__file__).resolve().parents[2]
    idx, _rel, _lane = strip_staging_rel_parts(scripts_dir.parts)
    return Path(*scripts_dir.parts[:idx]) if idx > 0 else scripts_dir.parent


def classify_poc_outcome(exit_code: int, stdout: str, stderr: str, timed_out: bool = False, memory_exceeded: bool = False) -> str:
    """Classifica l'esito del Referee PoC: EXPLOIT_CONFIRMED, HARNESS_ERROR o REFUTED."""
    if exit_code == 0 and not timed_out and not memory_exceeded:
        return "REFUTED"
    primary_err = stderr if stderr.strip() else stdout
    return "HARNESS_ERROR" if (not timed_out and not memory_exceeded and _HARNESS_ERR_RE.search(primary_err)) else "EXPLOIT_CONFIRMED"


def _is_reusable_sast_payload(data: Any) -> bool:
    """Verifica se un report SAST firmato e riusabile in DAST (PASS o UNVERIFIED non-polyglot-fail)."""
    if not isinstance(data, dict):
        return False
    tot_v = data.get("total_violations", 1)
    if isinstance(tot_v, bool) or not isinstance(tot_v, int) or tot_v != 0:
        return False
    if data.get("passed") is True:
        return True
    if data.get("passed") is None and str(data.get("status") or "").strip().upper() == "UNVERIFIED":
        poly = data.get("polyglot_lint")
        return poly is None or (isinstance(poly, dict) and poly.get("passed") is True)
    return False


def _prepare_verify_holdout_args(args: Any, sys_mod: Any) -> Optional[int]:
    if getattr(args, "verify_holdout", False):
        args.no_cache = True
    if not args.verify_holdout or args.overlay_staging:
        return None
    if (norm_profile := args.profile.strip().lower()) != "evaluator":
        fail_payload = {"status": "FAIL", "passed": False, "profile": norm_profile, "error": "--verify-holdout richiede --profile evaluator"}
        print(json.dumps(fail_payload, indent=2, ensure_ascii=False)) if args.json else sys_mod.stderr.write(f"[FAIL] {fail_payload['error']}\n")
        return 1
    args.overlay_staging = str(_resolve_hub_repo_root())
    return None


def _attach_optional_overlay_args(call_kwargs: Dict[str, Any], args: Any) -> None:
    for attr_nm, kw_nm, conv in (("lane_id", "lane_id", str), ("sast_report", "sast_report", Path), ("cov_json", "cov_json_out", Path)):
        if raw_v := getattr(args, attr_nm, None):
            call_kwargs[kw_nm] = conv(raw_v)
    if getattr(args, "with_coverage", False):
        call_kwargs["with_coverage"] = True
    if getattr(args, "browser_e2e", False):
        call_kwargs["run_browser_e2e"] = True
    if getattr(args, "allow_governance_overlay", False):
        call_kwargs["allow_governance_overlay"] = True
    if getattr(args, "strict_ci", False):
        call_kwargs["strict_ci"] = True


def _build_overlay_call_kwargs(args: Any, overlay_root: Path, shadow_timeout: float) -> Dict[str, Any]:
    call_kwargs: Dict[str, Any] = {"repo_root": overlay_root, "staging_dir": Path(args.staging_dir) if args.staging_dir else None, "timeout_sec": shadow_timeout, "profile": args.profile}
    if args.verify_holdout:
        call_kwargs["verify_holdout"], call_kwargs["no_cache"] = True, True
    elif getattr(args, "no_cache", False):
        call_kwargs["no_cache"] = True
    _attach_optional_overlay_args(call_kwargs, args)
    return call_kwargs


def _maybe_save_overlay_tracking_report(args: Any, overlay_root: Path, res: Dict[str, Any], out_payload: Any, write_rep_fn: Any) -> None:
    if args.output or args.report_to_tracking:
        saved_rep = write_rep_fn(res, overlay_root.resolve() / "nk_tracking", explicit_output=args.output)
        if isinstance(out_payload, dict) and not isinstance(res.get("report_signature"), dict):
            out_payload["tracking_report_file"] = str(saved_rep)


def _run_overlay_cli(args: Any, overlay_fn: Any, write_rep_fn: Any) -> int:
    overlay_root = Path(args.overlay_staging)
    res = overlay_fn(**_build_overlay_call_kwargs(args, overlay_root, max(float(args.timeout), 120.0)))
    out_payload = dict(res) if isinstance(res, dict) else res
    _maybe_save_overlay_tracking_report(args, overlay_root, res, out_payload, write_rep_fn)
    print(json.dumps(out_payload, indent=2, ensure_ascii=False)) if args.json else print(f"[DAST-OVERLAY-STAGING] Status: {res['status']} | Overlay Files: {res.get('overlay_files_count', 0)} | Cleaned: {res.get('sandbox_cleaned', False)} ({res.get('duration_sec', 0.0)} s)")
    return 0 if res.get("passed") else 1


def _mount_script_into_overlay(sb: Any, src_script: Path, overlay_root: Path, stg_dir: Path, norm_prof: str, copy_pkg_fn: Any, strip_paths: Sequence[str]) -> Tuple[str, List[str]]:
    for base_dir, check_strip in ((stg_dir, False), (overlay_root, True)):
        if base_dir.exists() and src_script.is_relative_to(base_dir):
            rel = src_script.relative_to(base_dir)
            rel_posix = rel.as_posix()
            if check_strip and norm_prof == "builder" and any(rel_posix == p or rel_posix.startswith(f"{p}/") for p in strip_paths):
                raise ValueError(f"Script holdout vietato in profilo builder: {rel_posix}")
            if not (sb.sandbox_dir / rel).is_file():
                sb.copy_file(src_script, rel_posix)
            return rel_posix, [str(sb.sandbox_dir), str((sb.sandbox_dir / rel).parent)]
    target_rel = src_script.name
    if (sb.sandbox_dir / target_rel).exists():
        target_rel = f"_nk_poc_{uuid.uuid4().hex[:8]}.py"
    sb.copy_file(src_script, target_rel)
    return target_rel, [str(sb.sandbox_dir)]


def _compose_sandbox_pythonpath(sb_dir: Path, py_roots: Sequence[str], src_script: Path, norm_prof: str, has_overlay: bool) -> str:
    ordered: List[str] = [str(sb_dir)] + [str(c) for n in ("scripts", "src", "src_app", "app", "backend") if (c := sb_dir / n).is_dir()]
    for r in py_roots:
        if r not in ordered:
            ordered.append(r)
    if norm_prof != "builder" and not has_overlay:
        for fallback in (str(src_script.parent), str(src_script.parent.parent)):
            if fallback not in ordered:
                ordered.append(fallback)
    return os.pathsep.join(ordered)


def _save_compact_poc_report(report: Any, outcome: str, src_script: Path, target_rel: str, overlay_root: Optional[Path], overlay_files_count: int, norm_prof: str, write_rep_fn: Any) -> Path:
    diag_dir = Path(tempfile.gettempdir()) / "nk_diagnostics"
    poc_path = diag_dir / f"dast_poc_{uuid.uuid4().hex[:8]}.json"
    compact_payload: Dict[str, Any] = {
        "sandbox_id": report.sandbox_id, "script": str(src_script), "target_rel": target_rel,
        "overlay_root": str(overlay_root) if overlay_root is not None else None, "profile": norm_prof,
        "outcome": outcome, "exit_code": report.exit_code, "success": report.success, "timed_out": report.timed_out,
        "memory_exceeded": report.memory_exceeded, "duration_sec": report.duration_sec,
        "peak_memory_bytes": report.peak_memory_bytes, "overlay_files_count": overlay_files_count,
        "stdout": report.stdout, "stderr": report.stderr,
    }
    return write_rep_fn(compact_payload, diag_dir, explicit_output=poc_path)


def _resolve_script_staging_dir(overlay_root: Optional[Path], args: Any) -> Optional[Path]:
    if overlay_root is not None:
        return resolve_staging_dir(overlay_root, lane_id=getattr(args, "lane_id", None), staging_dir=args.staging_dir)[0]
    return Path(args.staging_dir).resolve() if args.staging_dir else None


def _run_script_cli(args: Any, sys_mod: Any, asyncio_mod: Any, write_rep_fn: Any) -> int:
    from .e2e_pytest_helpers import DASTSandboxRunner
    from .sandbox_fs import ShadowSandbox, _strip_builder_holdouts_from_sandbox, copy_script_package_context
    from .staging_overlay import prepare_staging_overlay

    src_script = Path(args.script).resolve()
    if not src_script.is_file():
        sys_mod.stderr.write(f"Script non trovato: {src_script}\n")
        return 1
    norm_prof = args.profile.strip().lower()
    overlay_root = Path(args.overlay_staging).resolve() if args.overlay_staging else None
    if overlay_root is not None and not overlay_root.is_dir():
        err_msg = f"Root overlay non trovata: {overlay_root}"
        print(json.dumps({"status": "FAIL", "passed": False, "outcome": "HARNESS_ERROR", "error": err_msg}, indent=2)) if args.json else sys_mod.stderr.write(f"[FAIL] {err_msg}\n")
        return 1
    stg_dir = _resolve_script_staging_dir(overlay_root, args)
    sandbox_cls, cfg_cls, runner_cls = _facade_attr("ShadowSandbox", ShadowSandbox), _facade_attr("SandboxConfig", __getattr__("SandboxConfig")), _facade_attr("DASTSandboxRunner", DASTSandboxRunner)
    strip_fn, overlay_prep_fn, copy_pkg_fn = _facade_attr("_strip_builder_holdouts_from_sandbox", _strip_builder_holdouts_from_sandbox), _facade_attr("prepare_staging_overlay", prepare_staging_overlay), _facade_attr("copy_script_package_context", copy_script_package_context)

    async def _run() -> Tuple[Any, int, str]:
        with sandbox_cls() as sb:
            ov_count = 0
            if overlay_root is not None and stg_dir is not None:
                ov_files, _, _ = overlay_prep_fn(overlay_root, stg_dir, sb, norm_prof)
                ov_count = len(ov_files)
                target_rel, py_roots = _mount_script_into_overlay(sb, src_script, overlay_root, stg_dir, norm_prof, copy_pkg_fn, _BUILDER_STRIP_PATHS)
            else:
                target_rel, py_roots = copy_pkg_fn(sb, src_script, overwrite=True)
                if norm_prof == "builder":
                    strip_fn(sb.sandbox_dir)
            py_paths = _compose_sandbox_pythonpath(sb.sandbox_dir, py_roots, src_script, norm_prof, overlay_root is not None)
            return await runner_cls(cfg_cls(timeout_sec=float(args.timeout), env_vars={"PYTHONPATH": py_paths}, profile=norm_prof)).run_in_sandbox(sb, [sys_mod.executable, target_rel], target_script_name=target_rel), ov_count, target_rel

    report, ov_count, target_rel = asyncio_mod.run(_run())
    outcome = classify_poc_outcome(report.exit_code, report.stdout, report.stderr, report.timed_out, report.memory_exceeded)
    payload = {**report.model_dump(), "outcome": outcome, "poc_report_file": str(_save_compact_poc_report(report, outcome, src_script, target_rel, overlay_root, ov_count, norm_prof, write_rep_fn))}
    if overlay_root is not None:
        payload["overlay_root"], payload["overlay_files_count"] = str(overlay_root), ov_count
    if args.output or args.report_to_tracking:
        write_rep_fn(payload, (overlay_root / "nk_tracking") if overlay_root is not None else (src_script.parent.parent / "nk_tracking"), explicit_output=args.output)
    print(json.dumps(payload, indent=2, ensure_ascii=False)) if args.json else print(f"[DAST-SANDBOX] Success: {report.success} | Exit: {report.exit_code} | Outcome: {outcome}")
    return 0 if report.success else 1


def _dispatch_fe_shadow_cli(args: Any) -> int:
    from .staging_overlay import run_fe_shadow_cli_command
    fe_root = Path(args.overlay_staging) if args.overlay_staging else _resolve_hub_repo_root()
    return run_fe_shadow_cli_command(
        fe_root, args.fe_cmd, getattr(args, "lane_id", None), timeout_sec=max(float(args.timeout), 60.0),
        as_json=bool(args.json), overlay_staging=bool(args.overlay_staging or args.staging_dir or getattr(args, "lane_id", None)),
        staging_dir=Path(args.staging_dir) if args.staging_dir else None,
        use_external_cache=bool(getattr(args, "use_external_cache", True)),
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Interfaccia CLI per l'esecuzione isolata in Shadow Sandbox."""
    args = _build_cli_parser().parse_args(argv)
    from .e2e_and_audit import run_staging_shadow_verification
    sys_mod, asyncio_mod, write_rep_fn = _facade_attr("sys", sys), _facade_attr("asyncio", asyncio), _facade_attr("write_atomic_dast_report", write_atomic_dast_report)
    if (holdout_err := _prepare_verify_holdout_args(args, sys_mod)) is not None:
        return holdout_err
    if getattr(args, "fe_cmd", None):
        return _dispatch_fe_shadow_cli(args)
    if args.script:
        return _run_script_cli(args, sys_mod, asyncio_mod, write_rep_fn)
    if args.overlay_staging:
        return _run_overlay_cli(args, _facade_attr("run_staging_shadow_verification", run_staging_shadow_verification), write_rep_fn)
    _build_cli_parser().print_help()
    return 0
