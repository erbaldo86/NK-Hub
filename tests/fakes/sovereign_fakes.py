# -*- coding: utf-8 -*-
"""Fakes sovrani pure-stdlib per i test Grid-7 (Zero-Mock)."""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


@dataclass
class FakeSubprocessResult:
    """Risultato simulato pure-stdlib di subprocess.run."""

    returncode: int = 0
    stdout: str = ""
    stderr: str = ""
    args: Tuple[str, ...] = ()


def make_qbm_12_metrics(
    tests: int = 100,
    comb: float = 90.0,
    stmt: float = 90.0,
    branch: float = 80.0,
    duration_s: float = 4.2,
    failed: int = 0,
    skipped: int = 0,
    skills: int = 6,
    *,
    include_skills: bool = False,
) -> Dict[str, Any]:
    """Costruisce il payload canonico a 12 chiavi per Quality Baseline Manager."""
    passed = max(0, tests - failed - skipped)
    pass_rate = round((passed / tests) * 100.0, 2) if tests > 0 else 0.0
    payload: Dict[str, Any] = {
        "total_golden_tests": tests,
        "unit_tests_total": tests,
        "unit_tests_passed": passed,
        "unit_tests_pass_pct": pass_rate,
        "pass_rate_pct": pass_rate,
        "failed_tests": failed,
        "tests_skipped": skipped,
        "pytest_duration_s": duration_s,
        "statement_coverage_pct": stmt,
        "true_branch_coverage_pct": branch,
        "combined_coverage_pct": comb,
        "sast_critical_violations": 0,
    }
    if include_skills:
        payload["skills_audited"] = skills
    return payload


class FakeQbmRunner:
    """Runner fake pure-stdlib per measure_live_pytest_metrics."""

    def __init__(
        self,
        metrics: Optional[Dict[str, Any]] = None,
        *,
        fail_mode: bool = False,
    ) -> None:
        self.metrics: Dict[str, Any] = (
            dict(metrics) if metrics is not None else make_qbm_12_metrics()
        )
        self.fail_mode: bool = fail_mode
        self.calls: List[Dict[str, Any]] = []

    def __call__(
        self,
        workspace_root: Any = None,
        with_coverage: bool = False,
        include_staging: bool = False,
        lane_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Registra la chiamata e restituisce metriche QBM deterministiche."""
        self.calls.append(
            {
                "workspace_root": workspace_root,
                "with_coverage": with_coverage,
                "include_staging": include_staging,
                "lane_id": lane_id,
                **kwargs,
            }
        )
        if self.fail_mode:
            return {"unit_tests_passed": 0, "failed_tests": 1, "pass_rate_pct": 0.0}
        return dict(self.metrics)


class FakeWorkspaceBuilder:
    """Builder pure-stdlib di workspace Hub, External App e Online RO."""

    @staticmethod
    def make_hub(root: Path) -> Path:
        """Crea i marcatori minimi di un repository HUB_SOVEREIGN in root."""
        for rel in (
            ".agents/skills",
            "nk_genome",
            "scripts",
            "tests",
            "nk_tracking",
        ):
            (root / rel).mkdir(parents=True, exist_ok=True)
        (root / "scripts" / "tensor_rsi.py").write_text("X = 1\n", encoding="utf-8")
        return root

    @staticmethod
    def make_external_app(
        root: Path,
        name: str = "MySaas",
        tsconfig: Optional[Dict[str, Any]] = None,
    ) -> Path:
        """Crea un progetto EXTERNAL_APP sotto NK Proget/Locale/<name>."""
        app_root = root / "NK Proget" / "Locale" / name
        (app_root / "src").mkdir(parents=True, exist_ok=True)
        if tsconfig is not None:
            (app_root / "tsconfig.json").write_text(json.dumps(tsconfig), encoding="utf-8")
        return app_root

    @staticmethod
    def make_online_ro(root: Path, name: str = "Rel1") -> Path:
        """Crea una directory ONLINE_READONLY sotto NK Proget/Online/<name>."""
        online_root = root / "NK Proget" / "Online" / name
        (online_root / "src_app").mkdir(parents=True, exist_ok=True)
        return online_root


class FakeClock:
    """Orologio deterministico in-memory per test di lease, TTL e retry."""

    def __init__(self, start_ts: float = 1_700_000_000.0) -> None:
        self.now_ts: float = float(start_ts)
        self.sleeps: List[float] = []

    def __call__(self) -> float:
        return self.now_ts

    def now(self) -> float:
        return self.now_ts

    def advance(self, seconds: float) -> float:
        self.now_ts += float(seconds)
        return self.now_ts

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(float(seconds))
        self.now_ts += max(0.0, float(seconds))


class FakeHostEnv:
    """Mappa ambiente deterministica pure-stdlib per override DI senza mutare os.environ."""

    def __init__(self, initial: Optional[Dict[str, str]] = None) -> None:
        self._data: Dict[str, str] = dict(initial or {})

    def get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        return self._data.get(key, default)

    def __getitem__(self, key: str) -> str:
        return self._data[key]

    def __contains__(self, key: object) -> bool:
        return key in self._data

    def items(self) -> Any:
        return self._data.items()

    def to_dict(self) -> Dict[str, str]:
        return dict(self._data)


class FakeProcessBus:
    """Bus sottoprocessi deterministico che registra chiamate e restituisce FakeSubprocessResult."""

    def __init__(
        self,
        responses: Optional[Sequence[FakeSubprocessResult]] = None,
        *,
        default_result: Optional[FakeSubprocessResult] = None,
    ) -> None:
        self._queue: List[FakeSubprocessResult] = list(responses or ())
        self._default = default_result or FakeSubprocessResult(returncode=0, stdout="", stderr="")
        self.calls: List[Dict[str, Any]] = []

    def __call__(self, cmd: Any = (), *args: Any, **kwargs: Any) -> FakeSubprocessResult:
        self.calls.append({"cmd": cmd, "args": args, "kwargs": kwargs})
        if self._queue:
            return self._queue.pop(0)
        return FakeSubprocessResult(
            returncode=self._default.returncode,
            stdout=self._default.stdout,
            stderr=self._default.stderr,
            args=tuple(cmd) if isinstance(cmd, (list, tuple)) else (str(cmd),),
        )


class FakeKernel32:
    """Fake pure-stdlib per handle Win32 kernel32 (processi, attributi reparse, pipe)."""

    def __init__(
        self,
        *,
        pid_alive: bool = True,
        reparse_paths: Optional[Iterable[str]] = None,
        pipe_avail: int = 0,
        last_error: int = 0,
    ) -> None:
        self.pid_alive = pid_alive
        self.reparse_paths = {str(p) for p in (reparse_paths or ())}
        self.pipe_avail = pipe_avail
        self.last_error = last_error
        self.closed_handles: List[Any] = []

    def OpenProcess(self, _access: int, _inherit: bool, pid: int) -> int:
        return int(pid) if (self.pid_alive and pid > 0) else 0

    def GetProcessTimes(self, _h: Any, ct: Any, *_rest: Any) -> bool:
        if hasattr(ct, "value"):
            ct.value = 133_445_568_000_000_000
        return self.pid_alive

    def GetExitCodeProcess(self, _h: Any, code: Any) -> bool:
        if hasattr(code, "value"):
            code.value = 259 if self.pid_alive else 0
        return True

    def CloseHandle(self, handle: Any) -> bool:
        self.closed_handles.append(handle)
        return True

    def GetFileAttributesW(self, path_str: str) -> int:
        return (
            0x400
            if any(path_str.endswith(rp) or path_str == rp for rp in self.reparse_paths)
            else 0x80
        )

    def GetFileType(self, _handle: Any) -> int:
        return 3

    def PeekNamedPipe(
        self, _h: Any, _buf: Any, _sz: int, _read: Any, avail: Any, _left: Any
    ) -> bool:
        if hasattr(avail, "value"):
            avail.value = self.pipe_avail
        return True

    def GetLastError(self) -> int:
        return self.last_error


class FakePsutil:
    """Fake pure-stdlib per psutil (Process e net_connections)."""

    CONN_LISTEN: str = "LISTEN"

    @dataclass
    class _MemInfo:
        rss: int

    @dataclass
    class _Conn:
        status: str
        laddr: Any
        pid: int

    class _Proc:
        def __init__(self, pid: int, rss: int, children: Optional[List[Any]] = None) -> None:
            self.pid = pid
            self._rss = rss
            self._children = list(children or ())

        def memory_info(self) -> Any:
            return FakePsutil._MemInfo(rss=self._rss)

        def children(self, recursive: bool = True) -> List[Any]:
            _ = recursive
            return list(self._children)

    def __init__(
        self,
        *,
        rss_by_pid: Optional[Dict[int, int]] = None,
        listen_conns: Optional[List[Tuple[int, int]]] = None,
    ) -> None:
        self._rss_by_pid = dict(rss_by_pid or {})
        self._listen_conns = list(listen_conns or ())

    def Process(self, pid: int) -> Any:
        return FakePsutil._Proc(pid, self._rss_by_pid.get(pid, 1024))

    def net_connections(self, kind: str = "inet") -> List[Any]:
        _ = kind
        return [
            FakePsutil._Conn(
                status=self.CONN_LISTEN, laddr=type("Addr", (), {"port": port})(), pid=pid
            )
            for port, pid in self._listen_conns
        ]


class FakePlaywrightRoute:
    """Fake pure-stdlib per Playwright Route HTTP."""

    def __init__(self, url: str, events: List[Tuple[str, str]]) -> None:
        self.request = type("Req", (), {"url": url})()
        self._events = events

    def continue_(self) -> None:
        self._events.append(("http_continue", self.request.url))

    def abort(self, reason: str = "blockedbyclient") -> None:
        self._events.append((f"http_abort:{reason}", self.request.url))


class FakePlaywrightWs:
    """Fake pure-stdlib per Playwright WebSocketRoute."""

    def __init__(self, url: str, events: List[Tuple[str, str]]) -> None:
        self.url = url
        self._events = events

    def connect_to_server(self) -> None:
        self._events.append(("ws_connect", self.url))

    def close(self) -> None:
        self._events.append(("ws_close", self.url))


class FakePlaywrightContext:
    """Fake pure-stdlib per Playwright BrowserContext."""

    def __init__(
        self, *, service_workers: str = "", goto_error: Optional[BaseException] = None
    ) -> None:
        self.service_workers = service_workers
        self.goto_error = goto_error
        self.http_cb: Any = None
        self.ws_cb: Any = None
        self.visited_urls: List[str] = []
        self.closed = False

    def route(self, _pat: str, cb: Any) -> None:
        self.http_cb = cb

    def route_web_socket(self, _pat: str, cb: Any) -> None:
        self.ws_cb = cb

    def new_page(self) -> Any:
        ctx = self

        class _Page:
            def goto(self, url: str, **_kw: Any) -> None:
                if ctx.goto_error is not None:
                    raise ctx.goto_error
                ctx.visited_urls.append(url)

        return _Page()

    def close(self) -> None:
        self.closed = True


class FakePlaywrightFactory:
    """Factory context-manager pure-stdlib per sync_playwright() in test C6."""

    def __init__(
        self,
        *,
        launch_error: Optional[BaseException] = None,
        goto_error: Optional[BaseException] = None,
    ) -> None:
        self.launch_error = launch_error
        self.goto_error = goto_error
        self.launch_calls: List[Dict[str, Any]] = []
        self.contexts: List[FakePlaywrightContext] = []

    def __call__(self) -> FakePlaywrightFactory:
        return self

    def __enter__(self) -> FakePlaywrightFactory:
        return self

    def __exit__(self, *_args: Any) -> None:
        return None

    @property
    def chromium(self) -> Any:
        factory = self

        class _Chromium:
            def launch(self, **kwargs: Any) -> Any:
                factory.launch_calls.append(dict(kwargs))
                if factory.launch_error is not None:
                    raise factory.launch_error

                class _Browser:
                    def new_context(self, **ctx_kw: Any) -> FakePlaywrightContext:
                        ctx = FakePlaywrightContext(
                            service_workers=str(ctx_kw.get("service_workers", "")),
                            goto_error=factory.goto_error,
                        )
                        factory.contexts.append(ctx)
                        return ctx

                    def close(self) -> None:
                        return None

                return _Browser()

        return _Chromium()


class FakeStdioHarness:
    """Harness stdin/stdout/stderr in-memory con supporto .buffer per RPC e hook."""

    def __init__(self, input_data: bytes | str = b"") -> None:
        raw_in = input_data.encode("utf-8") if isinstance(input_data, str) else bytes(input_data)
        self.in_bytes = io.BytesIO(raw_in)
        self.out_bytes = io.BytesIO()
        self.err_bytes = io.BytesIO()
        self.stdin = io.TextIOWrapper(self.in_bytes, encoding="utf-8")
        self.stdout = io.TextIOWrapper(self.out_bytes, encoding="utf-8")
        self.stderr = io.TextIOWrapper(self.err_bytes, encoding="utf-8")

    def out_text(self) -> str:
        self.stdout.flush()
        return self.out_bytes.getvalue().decode("utf-8", errors="replace")

    def err_text(self) -> str:
        self.stderr.flush()
        return self.err_bytes.getvalue().decode("utf-8", errors="replace")


class FakeMutationWorkerPool:
    """Fake pure-stdlib di SharedBaseNVMeWorkerPool per test value_matrix."""

    def __init__(
        self,
        ws_root: Any = None,
        *,
        base_rc: int = 0,
        base_dur: float = 0.05,
        outcomes: Optional[List[Any]] = None,
        **_kwargs: Any,
    ) -> None:
        self.ws_root = ws_root
        self.base_rc = base_rc
        self.base_dur = base_dur
        self.outcomes = list(outcomes or ())

    def __enter__(self) -> FakeMutationWorkerPool:
        return self

    def __exit__(self, *_args: Any) -> None:
        return None

    def run_baseline(self, *_args: Any, **_kwargs: Any) -> Tuple[int, float]:
        return self.base_rc, self.base_dur

    def evaluate_mutants(
        self, *_args: Any, **_kwargs: Any
    ) -> Tuple[List[Any], bool, Optional[str]]:
        return list(self.outcomes), False, None


class FakeSBFLBridge:
    """Fake pure-stdlib di SBFLPytestBridge per test orchestration/RSI senza pytest reale."""

    def __init__(
        self,
        *,
        summary: Any = None,
        location: Any = None,
        flaky_ids: Optional[List[str]] = None,
    ) -> None:
        self.summary = summary
        self.location = location
        self.last_flaky_test_ids: List[str] = list(flaky_ids or ())
        self.last_flaky_filtered_count: int = len(self.last_flaky_test_ids)
        self.calls: List[Dict[str, Any]] = []

    def run_and_diagnose(self, **kwargs: Any) -> Tuple[Any, Any]:
        self.calls.append(dict(kwargs))
        return self.summary, self.location
