# -*- coding: utf-8 -*-
"""Fast hardening tests for the scaffolded PostToolUse advisory hook template."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import stat
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.external_project_scaffolder.governance_templates import (  # noqa: E402
    POST_TOOL_ADVISORY_HOOK_PY,
)


def _load_hook_module(tmp_path: Path, name: str = "code_shape_advisory_test") -> ModuleType:
    hook_path = tmp_path / ".agents" / "hooks" / "code_shape_advisory.py"
    hook_path.parent.mkdir(parents=True, exist_ok=True)
    hook_path.write_text(POST_TOOL_ADVISORY_HOOK_PY, encoding="utf-8", newline="\n")
    spec = importlib.util.spec_from_file_location(name, hook_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeCodeShape:
    def __init__(self) -> None:
        self.calls = 0

    def evaluate_file_shape(
        self, _rel: str, _src: str, profile: str = "app-repo"
    ) -> dict[str, Any]:
        self.calls += 1
        return {
            "profile": profile,
            "violations": [{"rule_id": "CS-TEST", "message": "hit"}],
        }

    def evaluate_baseline_ratchet(
        self, rep: dict[str, Any], _base: dict[str, Any]
    ) -> dict[str, Any]:
        return {"regressions": rep["violations"]}


@pytest.mark.fast
def test_advisory_hook_line_budget_and_ads_rejection(tmp_path: Path) -> None:
    assert len(POST_TOOL_ADVISORY_HOOK_PY.splitlines()) < 185
    mod = _load_hook_module(tmp_path, "advisory_hook_ads")
    root = tmp_path.resolve()
    for bad in (
        "",
        "   ",
        "foo.py:ads",
        r"C:\repo\a.py:stream",
        r"C:\repo\a.py::$DATA",
        "C:/repo/a.py:stream",
        "C:rel.py",
        ":hidden",
        "C:",
        r"\\server\share\a.py",
        r"\\?\C:\repo\a.py",
        "../outside/a.py",
    ):
        assert mod._confined_py(bad, root) is None, f"Path should be rejected: {bad!r}"

    valid_rel = mod._confined_py("pkg/app.py", root)
    assert valid_rel == (root / "pkg" / "app.py")
    valid_abs = mod._confined_py(str(root / "pkg" / "app.py"), root)
    assert valid_abs == (root / "pkg" / "app.py")


@pytest.mark.fast
def test_advisory_hook_stdin_cap_blocks_oversize_and_utf8_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mod = _load_hook_module(tmp_path, "advisory_hook_stdin_cap")
    assert mod._MAX_STDIN == 1_048_576
    loads_called = False
    orig_loads = json.loads

    def _spy_loads(raw: str, *args: Any, **kwargs: Any) -> Any:
        nonlocal loads_called
        loads_called = True
        return orig_loads(raw, *args, **kwargs)

    monkeypatch.setattr(mod.json, "loads", _spy_loads)
    monkeypatch.setattr(sys, "stdin", io.StringIO("x" * (mod._MAX_STDIN + 1)))
    assert mod.main() == 0
    assert loads_called is False
    assert orig_loads(capsys.readouterr().out) == {}

    # 4-byte UTF-8 stdin: < 1_048_576 chars, > 1_048_576 bytes (both StringIO and .buffer paths).
    four_byte = "\U0001f600" * 300_000
    assert len(four_byte) < mod._MAX_STDIN < len(four_byte.encode("utf-8"))
    for stream in (
        io.StringIO(four_byte),
        io.TextIOWrapper(io.BytesIO(four_byte.encode("utf-8")), encoding="utf-8"),
    ):
        monkeypatch.setattr(sys, "stdin", stream)
        assert mod.main() == 0
        assert loads_called is False
        assert orig_loads(capsys.readouterr().out) == {}


@pytest.mark.fast
def test_advisory_hook_stdin_valid_payload_calls_loads_and_eval(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mod = _load_hook_module(tmp_path, "advisory_hook_stdin_ok")
    loads_called = False
    orig_loads = json.loads

    def _spy_loads(raw: str, *args: Any, **kwargs: Any) -> Any:
        nonlocal loads_called
        loads_called = True
        return orig_loads(raw, *args, **kwargs)

    eval_calls: list[dict[str, Any]] = []

    def _spy_eval(payload: dict[str, Any]) -> dict[str, Any]:
        eval_calls.append(payload)
        return {"overwriteResult": "ok"}

    monkeypatch.setattr(mod.json, "loads", _spy_loads)
    monkeypatch.setattr(mod, "evaluate_payload", _spy_eval)
    small_payload = {"tool_name": "write_file", "tool_input": {"Path": "a.py"}}
    raw_small = json.dumps(small_payload)
    assert len(raw_small) <= mod._MAX_STDIN
    monkeypatch.setattr(sys, "stdin", io.StringIO(raw_small))
    assert mod.main() == 0
    assert loads_called is True
    assert eval_calls == [small_payload]
    assert orig_loads(capsys.readouterr().out) == {"overwriteResult": "ok"}


@pytest.mark.fast
def test_advisory_hook_check_one_rejects_non_regular_and_oversized(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mod = _load_hook_module(tmp_path, "advisory_hook_check_one")
    root = tmp_path.resolve()
    cs = _FakeCodeShape()
    orig_fdopen = os.fdopen

    dir_py = root / "dir_mod.py"
    dir_py.mkdir()
    assert mod._check_one(cs, None, root, "dir_mod.py") == ""
    assert cs.calls == 0

    reg_py = root / "reg_mod.py"
    reg_py.write_text("X = 1\n", encoding="utf-8")
    read_calls = 0

    def _spy_fdopen(fd: int, *args: Any, **kwargs: Any) -> Any:
        fh = orig_fdopen(fd, *args, **kwargs)
        orig_read = fh.read

        class _ProxyFH:
            def fileno(self) -> int:
                return fh.fileno()

            def read(self, n: int = -1) -> bytes:
                nonlocal read_calls
                read_calls += 1
                return orig_read(n)

            def __enter__(self) -> "_ProxyFH":
                return self

            def __exit__(self, *exc: Any) -> None:
                fh.close()

        return _ProxyFH()

    monkeypatch.setattr(os, "fdopen", _spy_fdopen)
    monkeypatch.setattr(stat, "S_ISREG", lambda _mode: False)
    assert mod._check_one(cs, None, root, "reg_mod.py") == ""
    assert read_calls == 0 and cs.calls == 0

    monkeypatch.setattr(stat, "S_ISREG", lambda mode: stat.S_IFMT(mode) == stat.S_IFREG)
    oversized = root / "big_mod.py"
    oversized.write_bytes(b"a = 1\n" * 50000)
    assert mod._check_one(cs, None, root, "big_mod.py") == ""
    assert read_calls == 0 and cs.calls == 0


@pytest.mark.fast
def test_advisory_hook_check_one_handles_oserror_and_concurrent_growth(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mod = _load_hook_module(tmp_path, "advisory_hook_check_one_oserr")
    root = tmp_path.resolve()
    cs = _FakeCodeShape()
    reg_py = root / "reg_mod.py"
    reg_py.write_text("X = 1\n", encoding="utf-8")

    open_calls = 0
    orig_open = os.open
    orig_lstat = os.lstat
    orig_fstat = os.fstat
    orig_fdopen = os.fdopen

    def _spy_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        nonlocal open_calls
        open_calls += 1
        return orig_open(path, flags, *args, **kwargs)

    def _fail_lstat(path: Any, *args: Any, **kwargs: Any) -> Any:
        if Path(path).name == "reg_mod.py":
            raise OSError("lstat denied")
        return orig_lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", _spy_open)
    monkeypatch.setattr(os, "lstat", _fail_lstat)
    assert mod._check_one(cs, None, root, "reg_mod.py") == ""
    assert open_calls == 0 and cs.calls == 0

    monkeypatch.setattr(os, "lstat", orig_lstat)

    def _fail_open(_path: Any, _flags: int, *_args: Any, **_kwargs: Any) -> int:
        raise OSError("open denied")

    monkeypatch.setattr(os, "open", _fail_open)
    assert mod._check_one(cs, None, root, "reg_mod.py") == ""
    assert cs.calls == 0

    monkeypatch.setattr(os, "open", orig_open)

    def _fail_fstat(_fd: int) -> Any:
        raise OSError("fstat denied")

    monkeypatch.setattr(os, "fstat", _fail_fstat)
    assert mod._check_one(cs, None, root, "reg_mod.py") == ""
    assert cs.calls == 0

    monkeypatch.setattr(os, "fstat", orig_fstat)

    def _grow_fdopen(fd: int, *args: Any, **kwargs: Any) -> Any:
        fh = orig_fdopen(fd, *args, **kwargs)

        class _GrowFH:
            def fileno(self) -> int:
                return fh.fileno()

            def read(self, _n: int = -1) -> bytes:
                return b"x" * 262145

            def __enter__(self) -> "_GrowFH":
                return self

            def __exit__(self, *exc: Any) -> None:
                fh.close()

        return _GrowFH()

    monkeypatch.setattr(os, "fdopen", _grow_fdopen)
    assert mod._check_one(cs, None, root, "reg_mod.py") == ""
    assert cs.calls == 0


@pytest.mark.fast
def test_advisory_hook_evaluate_payload_skips_non_utf8_and_reports_advisory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mod = _load_hook_module(tmp_path, "advisory_hook_eval")
    root = tmp_path.resolve()
    tools = root / "tools"
    tools.mkdir()
    (tools / "nk_code_shape.py").write_text("# stub\n", encoding="utf-8")
    (tools / "nk_code_shape_metrics.py").write_text("# stub\n", encoding="utf-8")

    fake_cs = _FakeCodeShape()
    fake_metrics = ModuleType("nk_code_shape_metrics")
    setattr(fake_metrics, "validate_safe_rel_path", lambda _r, _p, _fn: None)
    monkeypatch.setitem(sys.modules, "nk_code_shape", fake_cs)
    monkeypatch.setitem(sys.modules, "nk_code_shape_metrics", fake_metrics)
    monkeypatch.setattr(sys, "path", list(sys.path))

    (root / "bad_utf8.py").write_bytes(b"\xff\xfe\x80")
    (root / "good_mod.py").write_text("VALUE = 1\n", encoding="utf-8")

    assert mod._check_one(fake_cs, None, root, "bad_utf8.py") == ""
    assert fake_cs.calls == 0

    payload = {
        "tool_name": "multi_edit",
        "tool_input": {"files": ["bad_utf8.py", "good_mod.py"]},
    }
    res = mod.evaluate_payload(payload, repo_root=root)
    assert "[SHAPE-ADVISORY]" in res["overwriteResult"]
    assert "good_mod.py" in res["overwriteResult"]
    assert fake_cs.calls == 1
