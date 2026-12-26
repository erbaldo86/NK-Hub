# [ROLE]: Zero-Mock branch, regression, and mutant-killer tests for nk_hook_gate Wave 4B.
"""Zero-Mock tests covering nk_hook_gate helpers, FI-H1, deep-audit fixes, and M2 mutants."""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import pytest

HUB_ROOT = Path(__file__).resolve().parents[1]
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

import _hook_inline_helpers as hih
import nk_hook_gate as nhg
from _internal.nk_hook_gate import (
    cli_dispatch,
    json_io,
    post_tool_advisory,
    ro_security_rules,
    shell_redaction,
    worker_fence_helpers,
    write_gate,
    write_gate_shell_guards,
)


def _make_cli_args(**overrides: Any) -> Any:
    args = nhg._parse_slim_hook_args(
        ["write-gate", "--native-contract", "--conversation-id", "cid_fi_h1_test"]
    )
    vars(args).update(overrides)
    return args


def _eval_cmd(
    cmd: str, root: Path, *, cwd: str = "", strict_external: bool = False, is_subagent: bool = False
) -> dict[str, Any]:
    inp = {"CommandLine": cmd, **({"cwd": cwd} if cwd else {})}
    pay: dict[str, Any] = {"tool_name": "run_command", "tool_input": inp}
    if is_subagent:
        pay["is_subagent"] = True
    return write_gate.evaluate_pre_tool_use(pay, project_root=root, strict_external=strict_external)


def _make_dir_reparse(target: Path, link_p: Path) -> bool:
    try:
        os.symlink(str(target), str(link_p), target_is_directory=True)
        return True
    except OSError:
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(target), str(link_p))
            return True
        return False


def _remove_dir_reparse(link_p: Path) -> None:
    if os.name == "nt" and not link_p.is_symlink():
        os.rmdir(link_p)
    else:
        link_p.unlink(missing_ok=True)


def _setup_signed_lane_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    ws = tmp_path / "repo_ws"
    lane_file = ws / ".staging" / "lanes" / "lane_alpha" / "scripts" / "mod.py"
    lane_file.parent.mkdir(parents=True, exist_ok=True)
    lane_file.write_text("x = 1\n", encoding="utf-8")
    par_dir, la_dir, hooks_dir = tmp_path / "nk_par", tmp_path / "la", tmp_path / "nk_hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    key_path = la_dir / "nk_hub" / "report_signing_hmac.key"
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_bytes = b"0123456789abcdef0123456789abcdef"
    key_path.write_bytes(key_bytes)
    norm_ws = os.path.realpath(str(ws)).lower().replace("/", "\\").rstrip("\\")
    reg_path = (
        par_dir / hashlib.sha256(norm_ws.encode("utf-8")).hexdigest()[:12] / "lane_registry.json"
    )
    reg_path.parent.mkdir(parents=True, exist_ok=True)
    lane_rec = {
        "active": True,
        "owner_cid": "cid_owner_1",
        "authorized_cids": ["cid_helper_2"],
        "expires_at": time.time() + 3600.0,
    }
    lanes = {"lane_alpha": lane_rec}
    msg = b"nk-lane-registry-v1:" + json.dumps(
        {"version": 1, "lanes": lanes}, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    sig = hmac.new(key_bytes, msg, hashlib.sha256).hexdigest()
    reg_path.write_text(
        json.dumps({"version": 1, "lanes": lanes, "registry_hmac": sig}), encoding="utf-8"
    )
    t_env = str(tmp_path / "t_env")
    for env_k, env_v in (
        ("NK_PARALLEL_DIR", str(par_dir)),
        ("LOCALAPPDATA", str(la_dir)),
        ("NK_HOOKS_TEMP_DIR", str(hooks_dir)),
        ("TEMP", t_env),
        ("TMP", t_env),
    ):
        monkeypatch.setenv(env_k, env_v)
    for drop_k in ("NK_HOOK_DEBUG", "NK_AUTONOMOUS_QUEUE_PATH", *nhg._FAST_EX06_ENV):
        monkeypatch.delenv(drop_k, raising=False)
    return ws, lane_file


@pytest.mark.fast
def test_shell_redaction_non_readonly_open_branches() -> None:
    ok_cmds = (
        "echo hello",
        "open('a.txt', 'r')",
        "open('a.txt')",
        "open(mode='r')",
        "os.open('a.txt', os.O_RDONLY)",
        "os.open('a.txt', 0)",
        "Path('a.txt').open('r')",
        "io.open('a.txt', 'rb')",
    )
    bad_cmds = (
        "open(mode='w')",
        "open('a.txt', 'wb')",
        "open('a.txt').write('x')",
        "open('unbalanced'",
        "os.open('a.txt', os.O_WRONLY | os.O_CREAT)",
        "os.open('a.txt', flags)",
        "Path('a.txt').open('w')",
    )
    assert all(not shell_redaction._has_non_readonly_open(c) for c in ok_cmds)
    assert all(shell_redaction._has_non_readonly_open(c) for c in bad_cmds)


@pytest.mark.fast
def test_shell_redaction_prompt_masking_pipes_and_l1_003() -> None:
    base = "python scripts/demo.py --prompt=\"hello world\" --message='it''s fine'"
    srd = shell_redaction
    assert srd._mask_balanced_prompt_payloads(base, base).count('"__SAFE_PROMPT__"') == 2
    for raw_cmd, cand_s in (
        (
            r'python scripts/demo.py --prompt="a\" ; rm -rf /"',
            r'python scripts/demo.py --prompt="a\" ; rm -rf /"',
        ),
        ("", base),
        ('python scripts/../evil.py --prompt="ok"', 'python scripts/../evil.py --prompt="ok"'),
        (
            'powershell -EncodedCommand ZQBjAGgAbwA= --prompt="ok"',
            'powershell -EncodedCommand ZQBjAGgAbwA= --prompt="ok"',
        ),
        ("python scripts/demo.py --flag value", "python scripts/demo.py --flag value"),
    ):
        assert srd._mask_balanced_prompt_payloads(raw_cmd, cand_s) == cand_s
    # M2 mutant killer: shell_redaction.py:404 (_find_prompt_quote_end escapes)
    for txt, qch, expected in (
        ('"unterminated', '"', -1),
        (r'"a\"b"', '"', 6),
        (r'"a\\"', '"', 5),
        ("'a''b'", "'", 6),
    ):
        assert srd._find_prompt_quote_end(txt, 0, qch) == expected
    # L1-003: backtick-newline/CR inside double quotes rejected without looping
    assert (
        srd._split_unquoted_single_pipes("a | 'b | ''c''' | \"d | \\\"e\\\"\""),
        srd._step_dq_quote("`\n", 0, True, False, None),
        srd._step_dq_quote("`\r", 0, True, False, None),
        srd._scan_safe_ro_meta('echo "a`\nb"', allow_quoted_backtick=True),
    ) == (["a", "'b | ''c'''", '"d | \\"e\\""'], (0, '"', False), (0, '"', False), False)
    bad_pipes = (
        "a || b",
        "a | ",
        "| b",
        "a ; b",
        "a & b",
        "a\nb",
        "a | 'unclosed",
        'echo "a`\nb" | c',
    )
    assert all(srd._split_unquoted_single_pipes(bad) is None for bad in bad_pipes)


@pytest.mark.fast
def test_ro_security_extended_env_dump_branches() -> None:
    for verb, rest, seg, expected in (
        ("declare", [], "declare", True),
        ("declare", ["-p"], "declare -p", True),
        ("declare", ["-x"], "declare -x", True),
        ("declare", ["-x", "A=1"], "declare -x A=1", False),
        ("compgen", ["-e"], "compgen -e", True),
        ("compgen", ["-A", "export"], "compgen -A export", True),
        ("compgen", ["-A", "alias"], "compgen -A alias", False),
        ("awk", [], "awk '{print ENVIRON[\"K\"]}'", True),
        ("echo", ["hi"], "echo hi", False),
    ):
        assert ro_security_rules.is_extended_env_dump_words(verb, rest, seg) is expected


@pytest.mark.fast
def test_ro_security_paren_mutant_killer_and_sort_targets() -> None:
    # M2 mutant killer: ro_security_rules.py:65 (_step_paren_in_quote)
    for text, idx, in_q, expected in (
        ("''", 0, "'", (2, "'")),
        ("'", 0, "'", (1, "")),
        ('`"', 0, '"', (2, '"')),
        ("`", 0, '"', (1, '"')),
    ):
        assert ro_security_rules._step_paren_in_quote(text, idx, in_q) == expected
    assert ro_security_rules._extract_paren_body("Get('a'')b')", 3) == "'a'')b'"
    assert ro_security_rules._extract_paren_body("Get(unclosed", 3) == "unclosed"
    for words, expected in (
        (
            ["sort", "/o", "a.txt", "/o:b.txt", "--outp=c.txt", "--output", "d.txt", "-oe.txt"],
            ["a.txt", "b.txt", "c.txt", "d.txt", "e.txt"],
        ),
        (["sort", "-uo", "f.txt", "--", "-o", "no"], ["f.txt"]),
        (["sort", "/o"], ["__empty_redirect__"]),
        (["sort", "--output"], ["__empty_redirect__"]),
        (["sort", "-o"], ["__empty_redirect__"]),
    ):
        assert (
            ro_security_rules.extract_sort_output_targets(words, lambda s: s.strip("\"'"))
            == expected
        )
    # R2-L2-002 / R2-L2-003: ruff -o* and mypy --config-file/--python-executable/*-report
    for mod, m_args, bad in (
        ("ruff", ["check", "-oout.txt", "a.py"], True),
        ("ruff", ["check", "-o=out.txt", "a.py"], True),
        ("ruff", ["check", "--output-format=json", "a.py"], False),
        ("mypy", ["--config-file", "evil.ini", "a.py"], True),
        ("mypy", ["--python-executable=evil", "a.py"], True),
        ("mypy", ["--linecount-report", "out", "a.py"], True),
        ("mypy", ["--any-report=out", "a.py"], True),
    ):
        assert ro_security_rules.is_allowed_py_m_args_unsafe(mod, m_args, lambda _: False) is bad


@pytest.mark.fast
def test_shell_guards_ro_verbs_git_mutant_and_l4_002() -> None:
    wgs = write_gate_shell_guards
    assert (
        write_gate._check_worker_fence_cli_deny,
        write_gate._check_leaf_shell_cabina_write,
        write_gate._is_ro_worker_fence_seg,
    ) == (
        wgs._check_worker_fence_cli_deny,
        wgs._check_leaf_shell_cabina_write,
        wgs._is_ro_worker_fence_seg,
    )
    # M2 mutant killer: write_gate_shell_guards.py:129 (_is_wf_ro_git)
    for git_args, expected in (
        (["--no-pager", "status"], True),
        (["--no-pager"], False),
        (["-cfast=1", "status"], False),
        (["--no-pager", "diff", "--output=x"], False),
    ):
        assert wgs._is_wf_ro_git(git_args) is expected
    non_tmp_hub = Path(HUB_ROOT.anchor) / "NK_Test_Hub"
    abs_fence = (non_tmp_hub / "scripts" / "nk_worker_fence.py").as_posix()
    ws_fence = (wgs._WORKSPACE_ROOT / "scripts/nk_worker_fence.py").as_posix()
    for ro_seg in (
        "git status",
        "ruff check scripts/nk_worker_fence.py",
        "mypy scripts/nk_worker_fence.py",
        "bandit scripts/nk_worker_fence.py",
        "rg foo scripts/nk_worker_fence.py",
        "python -B -W ignore scripts/nk_verify_engine.py --run-deterministic",
        "python -E scripts/nk_worker_fence.py --help",
        "python scripts/ast_guard_validator.py scripts/nk_worker_fence.py",
        f'python "{abs_fence}" fence-status --root .',
    ):
        assert wgs._is_ro_worker_fence_seg(ro_seg, non_tmp_hub) is True, ro_seg
    # L4-002 & R2-L1-005: canonical Hub fence-status allowed; external cwd relative script denied
    ext_dir = Path(HUB_ROOT.anchor) / "NK_External_Target_Test"
    assert (
        _eval_cmd(f'python "{abs_fence}" fence-status --root .', non_tmp_hub).get("decision"),
        write_gate._check_worker_fence_cli_deny(f'python "{ws_fence}" fence-status --root .'),
        _eval_cmd(
            "python scripts/nk_worker_fence.py fence-status", non_tmp_hub, cwd=str(ext_dir)
        ).get("reason_code"),
    ) == ("allow", {}, "WORKER_FENCE_CLI_DENIED")
    for bad_seg in (
        "git -c core.fsmonitor=calc status",
        "git --git-dir=evil status",
        "git push origin main",
        "ruff check --fix scripts/nk_worker_fence.py",
        "ruff check -o=x.txt scripts/nk_worker_fence.py",
        "ruff format scripts/nk_worker_fence.py",
        "mypy --html-report out scripts/nk_worker_fence.py",
        "mypy --cache-dir x scripts/nk_worker_fence.py",
        "mypy --cache-dir=x scripts/nk_worker_fence.py",
        "mypy --config-file=evil.ini scripts/nk_worker_fence.py",
        "bandit -o out.json scripts/nk_worker_fence.py",
        "bandit -o=x.json scripts/nk_worker_fence.py",
        "bandit -c=x.yml scripts/nk_worker_fence.py",
        "rg --pre=evil foo scripts/nk_worker_fence.py",
        "python -c 'print(1)'",
        "python -x scripts/nk_worker_fence.py --help",
        "python -i scripts/nk_worker_fence.py --help",
        "python scripts/nk_verify_engine.py --run-deterministic --run-prover",
        "python scripts/ast_guard_validator.py --output=x.json",
        "python scripts/nk_worker_fence.py fence-revoke --root .",
        "& python scripts/nk_worker_fence.py --help",
        "python scripts/nk_worker_fence.py --help > out.txt",
        "python -B",
    ):
        assert wgs._is_ro_worker_fence_seg(bad_seg, HUB_ROOT) is False, bad_seg
    # R2-L2-004: variable-split with no single-segment hint still denied
    for obf_cmd in (
        "a=nk_worker_; b=fence; python scripts/$a$b.py fence-revoke",
        "a=nk_wo; b=rker_fe; c=nce; python scripts/$a$b$c.py status",
    ):
        assert (
            wgs._check_worker_fence_cli_deny(obf_cmd, HUB_ROOT).get("reason_code")
            == "WORKER_FENCE_CLI_DENIED"
        )


@pytest.mark.fast
def test_leaf_cabina_l4_001_cwd_l2_003_and_eval_cmd_mutant(tmp_path: Path) -> None:
    cab = tmp_path / "NK_Cabina"
    (cab / "state").mkdir(parents=True)
    (cab / ".cabina_control_plane").write_text("1\n", encoding="utf-8")
    wgs = write_gate_shell_guards
    # L4-001: quoted -WorkingDirectory C:/Temp must NOT bypass project_root=NK_Cabina
    spoof_cmd = 'echo "-WorkingDirectory C:/Temp"; Set-Content state/pwn.json hi'
    assert (
        wgs._check_leaf_shell_cabina_write(
            f"cd {cab.as_posix()}; git commit -m x", tmp_path, "cid1", is_leaf=False
        ),
        wgs._check_leaf_shell_cabina_write(spoof_cmd, cab, "cid1", is_leaf=True).get("reason_code"),
    ) == ({}, "LEAF_CABINA_WRITE_DENIED")
    # L2-003: lowercase cwd to holdout/.ssh/.gemini denied; cwd=NK_Cabina leaf write denied
    for bad_cwd in (
        str(HUB_ROOT / "tests" / "holdout"),
        str(tmp_path / ".ssh"),
        str(tmp_path / ".gemini" / "brain"),
    ):
        dec = _eval_cmd("git status", HUB_ROOT, cwd=bad_cwd)
        assert (dec.get("decision"), dec.get("reason_code")) == ("deny", "EX06_CWD_DENIED")
    leaf_dec = _eval_cmd("git commit -m x", HUB_ROOT, cwd=str(cab), is_subagent=True)
    # M2 mutant killer: write_gate.py:499 (_eval_write_cmd empty cmd_low vs mutating cmd)
    ctx_empty = write_gate._WriteGateCtx(
        "run_command", "run_command", {}, {}, HUB_ROOT, False, "", "", "", "c1"
    )
    inp_empty = write_gate._WriteTargetInputs("", "", "", "", [], "", False)
    smug = write_gate.evaluate_pre_tool_use(
        {
            "tool_name": "write_file",
            "tool_input": {"path": ".staging/a.py", "TargetFile": "scripts/b.py"},
        },
        project_root=HUB_ROOT,
    )
    assert (
        leaf_dec.get("reason_code"),
        write_gate._eval_write_cmd(ctx_empty, inp_empty),
        smug.get("reason_code"),
    ) == ("LEAF_CABINA_WRITE_DENIED", {}, "DUAL_KEY_TARGET_SMUGGLING")


@pytest.mark.fast
def test_cwd_sensitive_guard_temp_allow_and_decoy_chdir(tmp_path: Path) -> None:
    non_tmp_hub = Path(HUB_ROOT.anchor) / "NK_Test_Hub"
    cab = tmp_path / "NK_Cabina"
    (cab / "state").mkdir(parents=True)
    (cab / ".cabina_control_plane").write_text("1\n", encoding="utf-8")
    # Sensitive cwd (incl. under Online/), normalized key, dual-key & \\.\ denied; %TEMP% allowed
    onl_holdout = tmp_path / "NK Proget" / "Online" / "proj" / "tests" / "holdout"
    bad_cwds = (
        ({"cwd": str(tmp_path / ".aws")}, "EX06_CWD_DENIED"),
        ({"working_directory": str(tmp_path / ".gnupg")}, "EX06_CWD_DENIED"),
        ({"cwd": str(onl_holdout)}, "EX06_CWD_DENIED"),
        ({"Cwd": str(HUB_ROOT), "cwd": str(HUB_ROOT / "tests/holdout")}, "EX06_CWD_DENIED"),
        ({"Cwd": "\\\\.\\" + str(tmp_path / "vault")}, "INVALID_CWD"),
    )
    for extra, exp_code in bad_cwds:
        pay = {"tool_name": "run_command", "tool_input": {"CommandLine": "git status", **extra}}
        dec = write_gate.evaluate_pre_tool_use(pay, project_root=HUB_ROOT)
        assert (dec.get("decision"), dec.get("reason_code")) == ("deny", exp_code)
    py_tmp = (
        'python -c "import pathlib, tempfile; '
        "pathlib.Path(tempfile.gettempdir(), 'ok.txt').write_text('hi')\""
    )
    assert _eval_cmd("echo ok > %TEMP%/out.txt", non_tmp_hub, cwd="scripts")["decision"] == "allow"
    assert _eval_cmd(py_tmp, non_tmp_hub, cwd="tests")["decision"] == "allow"
    # Decoy --chdir before real Cabina --chdir caught via finditer; leaf cwd=Cabina denied
    decoy = f'echo " --chdir C:/Temp"; env --chdir={cab.as_posix()} echo ok; sc state/p.json hi'
    assert (
        write_gate_shell_guards._check_leaf_shell_cabina_write(
            decoy, non_tmp_hub, "cid1", is_leaf=True
        ).get("reason_code"),
        _eval_cmd("git add .", non_tmp_hub, cwd=str(cab), is_subagent=True).get("reason_code"),
    ) == ("LEAF_CABINA_WRITE_DENIED", "LEAF_CABINA_WRITE_DENIED")


@pytest.mark.fast
def test_json_io_stdin_and_atomic_write_helpers(tmp_path: Path) -> None:
    for raw, expected in (
        ('\ufeff{"a": 1}', ({"a": 1}, False)),
        ("   ", ({}, False)),
        ("{bad", ({}, True)),
        ('{"a": 1, "a": 2}', ({}, True)),
        ('{"a": NaN}', ({}, True)),
        ("[1, 2]", ({}, True)),
    ):
        assert json_io._read_stdin_payload_ex(stdin_text=raw) == expected

    class _FakeStream:
        def __init__(
            self, *, data: bytes | None = None, tty: bool = False, exc: Exception | None = None
        ) -> None:
            self._tty, self._exc = tty, exc
            if data is not None:
                self.buffer = io.BytesIO(data)

        def isatty(self) -> bool:
            return self._tty

        def read(self) -> str:
            if self._exc is not None:
                raise self._exc
            return ""

    for stream, expected in (
        (None, ({}, False)),
        (io.StringIO('{"k": "v"}'), ({"k": "v"}, False)),
        (_FakeStream(data=b'{"b": 2}'), ({"b": 2}, False)),
        (_FakeStream(tty=True), ({}, False)),
        (_FakeStream(exc=OSError("pipe broken")), ({}, False)),
        (_FakeStream(exc=RuntimeError("unexpected")), ({}, True)),
    ):
        assert json_io._read_stdin_payload_ex(stdin_stream=stream) == expected
    target = tmp_path / "atomic_state.json"
    json_io._write_json_atomic_str(str(target), {"streak": 7})
    assert (
        json_io._extract_args_dict({"args": "{bad_json"}, {}),
        json.loads(target.read_text(encoding="utf-8")),
        list(tmp_path.glob("*.tmp")),
    ) == ({"args": "{bad_json"}, {"streak": 7}, [])


@pytest.mark.fast
def test_fence_helpers_l1_001_l2_004_and_issue_req(tmp_path: Path) -> None:
    wfh = worker_fence_helpers
    # L1-001, L2-004 & R2-L5-005: cross-drive =, ADS =, quoted -Path=, -Dest:, copy/tee, prose ok
    targets = wfh._extract_mut_cmd_targets(
        'Set-Content -Path="evil.py:.staging/lanes/lane1/scripts/x.py" '
        "-Destination=D:\\evil.py -Dest:'foo.py' -FilePath=bar.py 42"
    )
    expected_tgts = {"evil.py:.staging/lanes/lane1/scripts/x.py", "D:\\evil.py", "foo.py", "bar.py"}
    assert (
        expected_tgts.issubset(set(targets))
        and wfh._extract_mut_cmd_targets('Set-Content "x') == []
    )

    repo, dropbox = tmp_path / "repo", tmp_path / "dropbox"
    repo.mkdir()
    dropbox.mkdir()
    doc = {"lane_id": "lane1", "mode": "lane_write", "write_allow": ["scripts/**"]}
    assert wfh.cmd_lane_write_violation(repo, doc, "cp a.py scripts/pwn.py") is not None
    assert (
        wfh.cmd_lane_write_violation(
            repo, doc, "Set-Content -Path=evil.py:.staging/lanes/lane1/scripts/x.py -Value hi"
        ),
        wfh.cmd_lane_write_violation(repo, doc, "rg copy conftest.py"),
        wfh.cmd_lane_write_violation(
            repo,
            doc,
            "cp -p -r .staging/lanes/lane1/scripts/a.py .staging/lanes/lane1/scripts/b.py",
        ),
        wfh.cmd_mutates_protected(
            'python scripts/nk_session_handoff.py --milestone-id "si copy conftest.py"'
        ),
    ) == ("FENCE_PATH_ESCAPE", None, None, False)

    valid_req = {**doc, "dropbox_dir": str(dropbox)}
    assert wfh.validate_issue_req(valid_req, repo_root=repo) is not None
    bad_reqs = (
        {"lane_id": "../bad"},
        {"lane_id": "lane1", "mode": "bad_mode"},
        {"lane_id": "lane1", "ttl_sec": True},
        {"lane_id": "lane1", "ttl_sec": 0},
        {"lane_id": "lane1", "conv_id": "../bad"},
        {"lane_id": "lane1", "owner_pid": False},
        {"lane_id": "lane1", "write_allow": [123]},
        {"lane_id": "lane1", "dropbox_dir": str(repo / "inner_db")},
    )
    assert all(wfh.validate_issue_req(req, repo_root=repo) is None for req in bad_reqs)


@pytest.mark.fast
def test_fence_helpers_single_write_zones(tmp_path: Path) -> None:
    repo, dropbox = tmp_path / "repo", tmp_path / "dropbox"
    repo.mkdir()
    dropbox.mkdir()
    st_rw = {
        "lane_id": "lane1",
        "mode": "lane_write",
        "write_allow": ["scripts/**"],
        "dropbox_dir": str(dropbox),
    }
    st_ro, st_bad_db = {**st_rw, "mode": "readonly"}, {**st_rw, "dropbox_dir": str(repo / "sub")}
    for st, target, zone in (
        (st_rw, str(dropbox / "out.txt"), "dropbox"),
        (st_ro, str(dropbox / "res.json"), "dropbox"),
        (st_rw, str(repo / ".staging/lanes/lane1/scripts/x.py"), "lane"),
    ):
        res, rc = worker_fence_helpers.check_single_write(repo, st, target)
        assert (rc, res.get("zone")) == (0, zone), (target, res)
    for st, target, code in (
        (st_rw, "", "FENCE_PATH_ESCAPE"),
        (st_rw, "a.txt:ads", "FENCE_PATH_ESCAPE"),
        (st_ro, str(dropbox / "bad.py"), "FENCE_READONLY_VIOLATION"),
        (st_rw, str(dropbox / "conftest.py"), "FENCE_PROTECTED_FILE"),
        (st_bad_db, str(repo / "sub" / "a.json"), "FENCE_PROTECTED_FILE"),
        (st_rw, str(repo / ".staging/lanes/lane1/docs/x.md"), "FENCE_SCOPE_DENIED"),
        (st_rw, str(repo / ".staging/lanes/lane1/conftest.py"), "FENCE_PROTECTED_FILE"),
        (st_ro, str(repo / ".staging/lanes/lane1/scripts/x.py"), "FENCE_READONLY_VIOLATION"),
        (st_rw, str(repo / "scripts/x.py"), "FENCE_WRITE_OUTSIDE_LANE"),
        (st_rw, ".staging/lanes/lane1/../../outside.py", "FENCE_PATH_ESCAPE"),
    ):
        res, rc = worker_fence_helpers.check_single_write(repo, st, target)
        assert (rc, res.get("error_code")) == (2, code), (target, res)


@pytest.mark.fast
def test_inline_staging_write_and_hmac(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ws, lane_file = _setup_signed_lane_env(tmp_path, monkeypatch)
    ws_pair = (str(ws), os.path.normcase(os.path.realpath(str(ws))))
    monkeypatch.setattr(nhg, "_inline_safe_ws_non_cabina", lambda *_a, **_kw: ws_pair)
    assert nhg._inline_has_active_worker_fence() is False
    for cid, exp in (
        ("cid_owner_1", True),
        ("cid_helper_2", True),
        ("cid_foreign", False),
        ("default_abc", False),
    ):
        assert hih._inline_verify_lane_hmac(str(ws), "lane_alpha", cid) is exp
    pay_ok = json.dumps(
        {
            "tool_name": "write_file",
            "conversation_id": "cid_owner_1",
            "tool_input": {"path": str(lane_file)},
        }
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(pay_ok))
    rc = nhg._try_inline_staging_write(
        ["write-gate", "--event", "PreToolUse", "--native-contract", "--project-root", str(ws)]
    )
    assert rc == 0 and json.loads(capsys.readouterr().out) == {"decision": "allow"}


@pytest.mark.fast
def test_inline_l2_005_006_and_mutants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = tmp_path / "ws"
    # L2-005 & L2-006: workspacePaths fallback + .wal. / .. trailing-dot rejection
    assert (
        nhg._inline_payload_ws_root({"workspacePaths": ["", str(ws)]}),
        cli_dispatch._extract_raw_payload_root({"workspace_paths": [str(ws)]}),
        hih._inline_stg_target(
            {"path": "/.staging/lanes/l1/.wal./x.json"},
            nhg._INLINE_STG_TARGET_KEYS,
            nhg._INLINE_STG_SENSITIVE,
        ),
    ) == (str(ws), str(ws), None)
    for raw_p, expected in (
        ("/.staging/lanes/l1/.wal./x.json", True),
        ("/.staging/lanes/l1/.. /x.py", True),
        ("/.staging/lanes/l1/./x.py", False),
    ):
        assert cli_dispatch._is_unsafe_staging_raw_path(raw_p) is expected
    # M2 mutant killers: _hook_inline_helpers.py:219 & nk_hook_gate.py:343
    for key, kt, cs, expected in (
        (123, ("path",), frozenset({"path"}), False),
        ("CustomKey", ("CustomKey",), frozenset(), True),
        (" target_File ", (), frozenset({"targetfile"}), True),
        ("other", ("path",), frozenset({"targetfile"}), False),
    ):
        assert hih._is_checked_path_key(key, kt, cs) is expected
    for k in ("NK_HOOKS_TEMP_DIR", "TEMP", "TMP", "TMPDIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: (_ for _ in ()).throw(OSError("no tmp")))
    no_dirs, active_wf = nhg._inline_collect_temp_hook_dirs(), nhg._inline_has_active_worker_fence()
    monkeypatch.setenv("TEMP", str(tmp_path / "t_env"))
    assert (
        no_dirs is None and active_wf is True and nhg._inline_collect_temp_hook_dirs() is not None
    )


@pytest.mark.fast
def test_inline_qdir_busy_and_ro_reparse_l2_002_l2_005(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    qd, sub = tmp_path / "queues", tmp_path / "queues" / "sub1"
    sub.mkdir(parents=True)
    (sub / "morning_report_1.md").write_text("ok", encoding="utf-8")
    (sub / "done.json").write_text('{"status": "COMPLETED"}', encoding="utf-8")
    b0 = hih._inline_qdir_busy(str(qd), "cid1")
    (sub / "active.json").write_text('{"status": "RUNNING"}', encoding="utf-8")
    b1 = hih._inline_qdir_busy(str(qd), "cid1")
    (sub / "STOP_QUEUE").write_text("1", encoding="utf-8")
    b2 = hih._inline_qdir_busy(str(sub), "cid1")
    (sub / "deferred_z2_cid1.json").write_text("{}", encoding="utf-8")
    assert (b0, b1, b2, hih._inline_qdir_busy(str(sub), "cid1")) == (False, True, False, True)
    # L2-005: .env / .ssh / governance_lock query triggers deep RO check
    assert all(
        cli_dispatch._ro_query_needs_deep({"Query": q}, (), ())
        for q in (".env", ".ssh", "governance_lock")
    )
    # L2-002 & R2-L1-003: symlink inside repo to holdout denied with explicit or default root
    repo, holdout = tmp_path / "ro_repo", tmp_path / "tests" / "holdout"
    (repo / "scripts").mkdir(parents=True)
    holdout.mkdir(parents=True)
    (holdout / "secret.py").write_text("SECRET = 1\n", encoding="utf-8")
    link_p = repo / "link_h"
    assert _make_dir_reparse(holdout, link_p) is True
    try:
        monkeypatch.setattr(cli_dispatch, "_WORKSPACE_ROOT", str(repo))
        ro_pay = {"tool_name": "read_file", "tool_input": {"path": "link_h/secret.py"}}
        ro_resp = cli_dispatch._fast_readonly_write_gate_resp(
            _make_cli_args(project_root=str(repo)), ro_pay, conv_id="cid_ro"
        )
        ro_none = cli_dispatch._fast_readonly_write_gate_resp(
            _make_cli_args(project_root=None), ro_pay, conv_id="cid_ro"
        )
        assert (
            cli_dispatch._ro_str_needs_deep_check("link_h/secret.py", (), (), str(repo)),
            cli_dispatch._ro_path_has_reparse("rel/a.py", None),
            cli_dispatch._ro_path_has_reparse("a\x00b.py", str(repo)),
            json.loads(ro_resp or "{}").get("decision"),
            json.loads(ro_none or "{}").get("decision"),
        ) == (True, True, True, "deny", "deny")
    finally:
        _remove_dir_reparse(link_p)


@pytest.mark.fast
def test_fi_h1_pre_shadow_l3_002_browser_l5_006_and_cli_res_mutant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def _boom(*_a: Any, **_kw: Any) -> Any:
        raise RuntimeError("injected_fault")

    # L3-002 & M2 mutant killer (cli_dispatch.py:499): shadow NEVER fails open on malformed/empty
    args_sh = _make_cli_args(subcommand="write-gate", event="PreToolUse", shadow=True)
    for parse_err in (True, False):
        rc = cli_dispatch._handle_write_gate_cli(args_sh, "cid_fi", {}, parse_err)
        assert (rc, json.loads(capsys.readouterr().out)["decision"]) == (0, "deny")
    _, res_mal = cli_dispatch._eval_write_gate_cli_res(args_sh, "cid_fi", {}, True)
    args_cmd = _make_cli_args(command="git status", project_root=str(tmp_path))
    _, res_cmd = cli_dispatch._eval_write_gate_cli_res(args_cmd, "cid_fi", {}, False)
    assert res_mal.get("hard_deny") is True and res_cmd.get("decision") != "deny"
    # L5-006 & R2-L1-002: browser-loopback propagates in dispatch/main; slim flags & non-PreTool ok
    from _internal.nk_hook_gate import browser_loopback_state

    bl_args = nhg._parse_slim_hook_args(
        ["browser-loopback", "--action=revoke", "--ports=8080", "--ttl-sec=60", "--lease-id=l1"]
    )
    bl_vals = (bl_args.action, bl_args.ports, bl_args.ttl_sec, bl_args.lease_id)
    assert bl_vals == ("revoke", "8080", "60", "l1")
    monkeypatch.setattr(browser_loopback_state, "handle_browser_loopback_cli", _boom)
    bl_cli = _make_cli_args(
        subcommand="browser-loopback", event="Unknown", project_root=str(tmp_path)
    )
    with pytest.raises(RuntimeError, match="injected_fault"):
        cli_dispatch.dispatch_hook_cli(bl_cli, env={})
    with pytest.raises(RuntimeError, match="injected_fault"):
        nhg.main(["browser-loopback", "--action", "status", "--project-root", str(tmp_path)])
    assert (
        nhg._emit_internal_hook_error(["session-start"], RuntimeError("x")),
        capsys.readouterr().out.strip(),
    ) == (0, "{}")
    monkeypatch.setattr(cli_dispatch, "_fast_readonly_write_gate_resp", _boom)
    rc_f = cli_dispatch._handle_write_gate_cli(
        args_sh, "cid_fi", {"tool_name": "write_file", "tool_input": {"path": "x.py"}}, False
    )
    out_f = json.loads(capsys.readouterr().out)
    monkeypatch.setattr(cli_dispatch, "_parse_stdin_text_payload", _boom)
    assert (
        rc_f,
        out_f["decision"],
        "RuntimeError" in out_f["reason"],
        cli_dispatch.dispatch_hook_cli(args_sh, stdin_text="{}", env={}),
        json.loads(capsys.readouterr().out)["decision"],
    ) == (0, "deny", True, 0, "deny")


@pytest.mark.fast
def test_fi_h1_post_tool_use_non_blocking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def _boom(*_a: Any, **_kw: Any) -> Any:
        raise RuntimeError("injected_post_fault")

    bad_py = tmp_path / "viol.py"
    bad_py.write_text("a = 1; b = 2\n", encoding="utf-8")
    assert (
        post_tool_advisory._evaluate_payload_shape(
            {"tool_name": "write_file", "tool_input": {"path": str(bad_py)}, "error": {}}, tmp_path
        )
        == {}
    )
    monkeypatch.setattr(post_tool_advisory, "evaluate_post_tool_advisory", _boom)
    rc_p1 = post_tool_advisory.handle_post_tool_use_cli(
        {"tool_name": "write_file"}, False, tmp_path
    )
    assert (rc_p1, json.loads(capsys.readouterr().out)) == (0, {})
    args_post = _make_cli_args(
        subcommand="post-tool-use", event="PostToolUse", project_root=str(tmp_path)
    )
    monkeypatch.setattr(cli_dispatch, "_resolve_proj_root_path", _boom)
    rc_p2 = cli_dispatch._handle_post_tool_use_dispatch(args_post, "cid_fi", {}, False)
    assert (rc_p2, json.loads(capsys.readouterr().out)) == (0, {})
    monkeypatch.setattr(cli_dispatch, "_parse_stdin_text_payload", _boom)
    rc_d_post = cli_dispatch.dispatch_hook_cli(args_post, stdin_text="{}", env={})
    assert (rc_d_post, json.loads(capsys.readouterr().out)) == (0, {})


@pytest.mark.integration
def test_isolated_stdlib_smoke_denies_online_without_pydantic() -> None:
    hook_script = HUB_ROOT / "scripts" / "nk_hook_gate.py"
    probe_code = (
        "import io, json, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import nk_hook_gate\n"
        "pay = {'tool_name': 'write_file', 'tool_input': {'path': 'NK Proget/Online/blocked.py'}}\n"
        "sys.stdin = io.StringIO(json.dumps(pay))\n"
        "rc = nk_hook_gate.main(['write-gate', '--event', 'PreToolUse', '--native-contract'])\n"
        "assert rc == 0 and 'pydantic' not in sys.modules\n"
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-u", "-c", probe_code, str(hook_script.parent)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout.strip())["decision"] == "deny"
