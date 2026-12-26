# -*- coding: utf-8 -*-
"""Zero-Mock suite for Wave 4B complexity decomposition, Round-1 fixes, and M2 mutant killers."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.nk_session_bootstrap import handoff_verify, preflight_ssot, temp_gc
from _internal.nk_session_bootstrap.bootstrap import NKSessionBootstrap
from _internal.nk_session_handoff import (
    _select_rotated_anchor_lines,
    _write_anchor_line_with_rotation,
    cli as handoff_cli,
    cli_commands,
    handoff_engine,
    resume_from_anchor,
    session_state,
)
from _internal.nk_verify_engine import dynamic_probes, lens_panel, sarif_normalizer, sarif_parsers
from _internal.win32_2pc_engine import TwoPhaseCommitEngine, WriteAheadLogManager, promoter
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError, Win32LockTimeoutError
from _internal.win32_2pc_engine.mutex import Win32NamedMutex

_DEFAULT_BL_JSON = (
    '{"schema_version":"5.0","metrics":'
    '{"unit_tests_total":{"value":42},"unit_tests_pass_pct":{"value":100.0}}}'
)


def _seed_repo(root: Path, *, with_baseline: bool = True) -> Path:
    for rel in ("scripts", "nk_tracking/handoff", "nk_tracking/anchor"):
        (root / rel).mkdir(parents=True, exist_ok=True)
    (root / "scripts" / "sample.py").write_text("VALUE = 1\n", encoding="utf-8")
    if with_baseline:
        (root / "nk_tracking" / "quality_baseline.json").write_text(
            _DEFAULT_BL_JSON, encoding="utf-8"
        )
    return root


@pytest.mark.fast
def test_handoff_cli_roots_and_standalone_subcommands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _seed_repo(tmp_path / "cli_repo")
    explicit = SimpleNamespace(root=str(repo), project_root=str(repo))
    default = SimpleNamespace(root=None, project_root=None)
    assert cli_commands.resolve_cli_roots(explicit, repo) == (repo.resolve(), repo.resolve())
    assert cli_commands.resolve_cli_roots(default, repo) == (repo, repo)
    assert (cli_commands.estimate_cli_tokens(0), cli_commands.estimate_cli_tokens(20)) == (0, 5)
    assert handoff_cli.main(["--root", str(repo), "--turn", "invalid"]) == 2
    assert json.loads(capsys.readouterr().out)["passed"] is False
    assert handoff_cli.main(["--root", str(repo), "--record-wave", "1", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "DRY_RUN"
    assert handoff_cli.main(["--root", str(repo), "--generate-active-context", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "DRY_RUN"


@pytest.mark.fast
def test_handoff_cli_checkpoint_and_resume(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _seed_repo(tmp_path / "cli_cp_repo")
    args_cp = ["--root", str(repo), "--checkpoint-turn", "2", "--milestone-id", "M-CLI"]
    assert handoff_cli.main([*args_cp, "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["turn"] == 2
    with pytest.raises(ValueError, match="turno FSM"):
        handoff_cli.main(["--root", str(repo), "--checkpoint-turn", "0", "--dry-run"])
    assert handoff_cli.main(args_cp) == 0
    capsys.readouterr()
    assert handoff_cli.main(["--root", str(repo), "--resume-from-anchor"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "RESUMED"


@pytest.mark.fast
def test_handoff_cli_prompt_persistence_and_auto_checkpoint(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _seed_repo(tmp_path / "cli_out_repo")
    out_dir, rf, run_cli = repo / "nk_tracking" / "handoff", f"--root={repo}", handoff_cli.main
    assert run_cli([rf, "--auto-checkpoint", "--turn=2", "--conversation-id=c1", "--dry-run"]) == 0
    auto_out = json.loads(capsys.readouterr().out)
    assert (auto_out["status"], auto_out["metadata"]["turn_phase"]) == ("DRY_RUN", "TURN_2")
    t11 = [
        rf,
        "--compile-template-11",
        "--persist-brief-id=IB-20261226-ABC123",
        f"--output-dir={out_dir}",
    ]
    assert run_cli([*t11, "--prompt-text=Implement modular handoff helpers."]) == 0
    assert "Template 11" in capsys.readouterr().out
    latest = json.loads((out_dir / "session_handoff_latest.json").read_text(encoding="utf-8"))
    assert (out_dir / "next_session_prompt.md").is_file()
    assert Path(latest["intent_brief_path"]).is_file()
    assert run_cli([rf, "--auto-checkpoint", "--conversation-id=c2", "--milestone-id=M-AUTO"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "CHECKPOINT_SAVED"


@pytest.mark.fast
def test_handoff_hard_denies_tail_and_shard_rehydration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hooks_dir = tmp_path / "nk_hooks"
    hooks_dir.mkdir()
    hd_txt = (
        '{bad\n{"code":"DENY_A","target":"a.py","reason":"r1"}\n'
        '{"code":"DENY_B","target":"b.py","reason":"r2"}\n'
    )
    (hooks_dir / "hard_denies_cid_ok.jsonl").write_text(hd_txt, encoding="utf-8")
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hooks_dir))
    assert handoff_cli._read_hard_denies_tail("../bad") == []
    assert handoff_cli._read_hard_denies_tail("cid_missing") == []
    assert [e["code"] for e in handoff_cli._read_hard_denies_tail("cid_ok", max_items=1)] == [
        "DENY_B"
    ]
    with monkeypatch.context() as mp:
        mp.setattr(handoff_cli, "is_reparse_entry", lambda _p: True)
        assert handoff_cli._read_hard_denies_tail("cid_ok") == []

    gen_dir = tmp_path / "nk_genome"
    gen_dir.mkdir()
    (gen_dir / "dom00.json").write_text(
        '{"global_hygiene_profile":{"strict":true},"docs_and_setup_index":{},"milestone_anchor_id":"M-SHARD"}',
        encoding="utf-8",
    )
    dom1_json = (
        '{"domain":{"domain_id":"DOM-01","name":"Core","primary_skill":"NK-Core","keywords":["boot"]},'
        '"skills_index":{"NK-Core":{"sector":"Core"}},"scripts_index":{"core.py":{"cli_flags":["--json"]}},'
        '"native_agents_index":{"agent_x":{"enable_write_tools":false}},'
        '"intent_dispatch_table":{"boot":["NK-Core","MODE_D"],"audit":{"domain_id":"DOM-01"}}}'
    )
    (gen_dir / "dom01.json").write_text(dom1_json, encoding="utf-8")
    (gen_dir / "dom06.json").write_text('{"release":"1.0"}', encoding="utf-8")
    shards = {
        "DOM-00": "dom00.json",
        "DOM-01": "dom01.json",
        "DOM-06": "dom06.json",
        "DOM-02": "x.json",
    }
    slim_m = {"domains": {"DOM-99": {"name": "Fallback"}}, "shards": shards}
    rehyd = handoff_cli.rehydrate_manifest_from_shards(gen_dir / "manifest.json", slim_m)
    assert rehyd["milestone_anchor_id"] == "M-SHARD"
    assert "NK-Core" in rehyd["skills_index"]
    assert "core.py" in rehyd["scripts_index"]
    assert "agent_x" in rehyd["native_agents_index"]
    assert rehyd["release_meta"]["release"] == "1.0"
    assert "DOM-99" in rehyd["domains"]


@pytest.mark.fast
def test_session_state_orch_cids_and_workspace_sha(tmp_path: Path) -> None:
    out_cids: set[str] = set()
    tree = {
        "status": "ACTIVE",
        "owner_cid": "cid_root_1",
        "children": [
            "cid_leaf_2",
            ["cid_nested_a", {"cid": "cid_nested_b"}],
            123,
            "auto",
            {"status": "DONE", "cid": "cid_inactive_3"},
            {"active": False, "cid": "cid_inactive_4"},
            {"worker_cid": "cid_worker_5", "tasks": [{"child_cid": "cid_child_6"}]},
        ],
    }
    session_state._extract_cids_from_orch_node(tree, out_cids)
    assert out_cids == set(
        "cid_root_1 cid_leaf_2 cid_nested_a cid_nested_b cid_worker_5 cid_child_6".split()
    )
    deep_out: set[str] = set()
    session_state._extract_cids_from_orch_node(["cid_too_deep"], deep_out, depth=7)
    assert deep_out == set()
    assert len(session_state._compute_workspace_state_sha256(tmp_path / "missing")) == 64

    repo = _seed_repo(tmp_path / "sha_repo")
    old_t = time.time() - 10.0
    for idx in range(18):
        fp = repo / "scripts" / f"mod_{idx:02d}.py"
        fp.write_text(f"V = {idx}\n", encoding="utf-8")
        os.utime(fp, (old_t, old_t))
    sha1 = session_state._compute_workspace_state_sha256(repo)
    assert session_state._compute_workspace_state_sha256(repo) == sha1
    session_state._FILE_HASH_MEMO.clear()
    assert session_state._compute_workspace_state_sha256(repo) == sha1
    (repo / "scripts" / "mod_00.py").write_text("V = 999\n", encoding="utf-8")
    assert session_state._compute_workspace_state_sha256(repo) != sha1


@pytest.mark.fast
def test_session_state_baseline_source_and_nonfinite_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    is_num = session_state._is_num
    vals = (42, True, float("inf"), float("-inf"), float("nan"), 10**400)
    assert [is_num(v) for v in vals] == [True] + [False] * 5

    repo = _seed_repo(tmp_path / "bl_src_repo")
    diag_dir = tmp_path / "diag_iso"
    diag_dir.mkdir()
    monkeypatch.setenv("NK_DIAGNOSTICS_DIR", str(diag_dir))
    sess_dir = repo / "nk_tracking" / "sessions" / "cid_live_1"
    sess_dir.mkdir(parents=True)
    art = sess_dir / "pytest_iso_last.json"
    resolve = session_state.resolve_baseline_verification_source
    art.write_text(
        '{"exit_code":0,"passed":77,"failed":0,"errors":0,"success":true}', encoding="utf-8"
    )
    assert resolve(repo, "cid_live_1") == (77, 100.0, True, "LIVE_PYTEST_ARTIFACT")
    art.write_text("{corrupt_json", encoding="utf-8")
    assert resolve(repo, "cid_live_1") == (42, 100.0, False, "DISK_BASELINE_UNVERIFIED_IN_SESSION")
    bl = repo / "nk_tracking" / "quality_baseline.json"
    bl.write_text(
        '{"metrics":{"unit_tests_total":1e309,"unit_tests_pass_pct":1e309}}', encoding="utf-8"
    )
    assert session_state._read_disk_baseline_fallback(repo) is None
    bl.write_text("{corrupt", encoding="utf-8")
    assert resolve(repo, "cid_live_1") == (0, 0.0, False, "FALLBACK_UNVERIFIED")
    assert art.read_text(encoding="utf-8") == "{corrupt_json"
    assert bl.read_text(encoding="utf-8") == "{corrupt"


@pytest.mark.fast
def test_sarif_parsers_hardening_and_pyproject_deps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parsers = sarif_parsers
    assert parsers._mk("ruff", "E1", "a.py", "not_int", "HIGH", "m", tmp_path)["line"] == 0
    assert parsers._parse_ruff(0, "", tmp_path) == ("PASS", [])
    bad_calls = (
        (parsers._parse_ruff, 2, "[]"),
        (parsers._parse_ruff, 0, '["bad"]'),
        (parsers._parse_gitleaks, 0, '{"results":["bad"]}'),
        (parsers._parse_bandit, 0, '{"results":["bad"]}'),
        (parsers._parse_pip_audit, 0, '{"dependencies":[{"name":"p","vulns":"bad"}]}'),
        (parsers._parse_eslint, 0, '[{"filePath":"a.js","messages":"bad"}]'),
    )
    assert [fn(rc, out, tmp_path) for fn, rc, out in bad_calls] == [("UNVERIFIED", [])] * 6
    es_raw = (
        '[{"filePath":"a.js","messages":'
        '[{"ruleId":"r","line":"x","severity":"bad","message":"m"}]}]'
    )
    es_st, es_it = parsers._parse_eslint(1, es_raw, tmp_path)
    assert (es_st, es_it[0]["line"], es_it[0]["severity"]) == ("FAIL", 0, "LOW")

    pp = tmp_path / "pyproject.toml"
    cases = (
        ('[project.optional-dependencies]\ndev = ["pytest"]\n', True),
        ('[dependency-groups]\nlint = ["ruff"]\n', True),
        ('[tool.poetry.dependencies]\npython = "^3.12"\n', False),
        ('[tool.poetry.dependencies]\npython = "^3.12"\nhttpx = "*"\n', True),
        ("[invalid toml", True),
    )
    assert [
        (pp.write_text(txt, encoding="utf-8"), parsers._pyproject_has_deps(pp))[1]
        for txt, _exp in cases
    ] == [exp for _t, exp in cases]
    lock_sha = "a" * 64
    (tmp_path / "oracle_lock.json").write_text(
        json.dumps({"files": {"app.py": {"sha256": lock_sha}}}), encoding="utf-8"
    )
    assert parsers._lock_files_has_sha(tmp_path, "oracle_lock.json", lock_sha) is True
    with monkeypatch.context() as mp:
        mp.setattr(sarif_normalizer, "is_reparse_entry", lambda _p: True)
        assert parsers._lock_files_has_sha(tmp_path, "oracle_lock.json", lock_sha) is False


@pytest.mark.fast
def test_fi_h3_cli_tool_containment_and_diag_truncation(tmp_path: Path) -> None:
    d_trunc: Dict[str, str] = {}
    sarif_normalizer._record_tool_diag(None, "ruff", "ignored")
    sarif_normalizer._record_tool_diag(d_trunc, "ruff", "")
    assert "ruff" not in d_trunc
    sarif_normalizer._record_tool_diag(d_trunc, "ruff", "x" * 400)
    assert len(d_trunc["ruff"]) == 300

    run_cli = sarif_normalizer._run_cli_tool
    diags: Dict[str, str] = {}
    st_miss, _ = run_cli("ruff", ["ruff"], tmp_path, which_fn=lambda _t: None, diagnostics=diags)
    assert (st_miss, diags["ruff"]) == ("TOOL_MISSING", "TOOL_MISSING")
    excs = (
        subprocess.TimeoutExpired(["ruff"], 1.0),
        subprocess.CalledProcessError(2, ["ruff"]),
        OSError("io"),
        ValueError("bad"),
        TypeError("type"),
        RuntimeError("boom"),
    )
    for exc_obj in excs:
        err_d: Dict[str, str] = {}

        def _raise_err(*_a: Any, _e: Exception = exc_obj, **_kw: Any) -> Any:
            raise _e

        st, items = run_cli(
            "ruff",
            ["ruff"],
            tmp_path,
            run_sub_fn=_raise_err,
            which_fn=lambda _t: "ruff",
            diagnostics=err_d,
        )
        assert (st, items, type(exc_obj).__name__ in err_d["ruff"]) == ("UNVERIFIED", [], True)
    with pytest.raises(TypeError, match="unexpected keyword"):
        run_cli("ruff", ["ruff"], tmp_path, bogus_flag=True)


@pytest.mark.fast
def test_fi_h3_node_fallback_ast_guard_and_malformed_appsec(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "package.json").write_text('{"name":"demo"}\n', encoding="utf-8")
    (tmp_path / "package-lock.json").write_text("{}\n", encoding="utf-8")

    for bad_findings in ("not_a_list", ["non_mapping"]):
        diag_app: Dict[str, str] = {}
        appsec_stub = SimpleNamespace(
            scan_appsec_directory=lambda *_a, _bf=bad_findings, **_kw: {
                "status": "FAIL",
                "findings": _bf,
            }
        )
        st, items = sarif_normalizer._run_appsec_static_check(
            appsec_stub, tmp_path, ["src/app.py"], diag_app
        )
        assert (st, items, "appsec_static" in diag_app) == ("UNVERIFIED", [], True)

    from _internal.ast_guard_validator import appsec_engine as ae_mod

    diag_og: Dict[str, str] = {}
    with monkeypatch.context() as mp:
        mp.setattr(
            ae_mod, "run_opengrep_scan", lambda *_a, **_kw: {"status": "FAIL", "findings": ["bad"]}
        )
        og_st, og_items = sarif_normalizer._run_opengrep(
            tmp_path, ["src/app.py"], None, None, 2.0, diag_og
        )
    assert (og_st, og_items, "opengrep" in diag_og) == ("UNVERIFIED", [], True)

    fb_st, fb_d = {"eslint": "TOOL_MISSING"}, {}
    out_fb = sarif_normalizer._maybe_run_js_fallback(
        tmp_path,
        ["src/a.js"],
        fb_st,
        None,
        run_sub_fn=None,
        which_fn=lambda _t: (_ for _ in ()).throw(TypeError("node err")),
        timeout_sec=2.0,
        diagnostics=fb_d,
    )
    assert (out_fb, fb_st["node_check"], "TypeError" in fb_d["node_check"]) == (
        [],
        "UNVERIFIED",
        True,
    )

    monkeypatch.setattr(
        sarif_normalizer,
        "_run_ast_guard",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("ag boom")),
    )
    tools = {"ruff", "mypy", "bandit", "gitleaks", "npm"}
    res = sarif_normalizer.run_deterministic_sarif_audit(
        tmp_path,
        files=["src/app.py"],
        run_sub_fn=lambda *_a, **_kw: (_ for _ in ()).throw(
            subprocess.TimeoutExpired(["tool"], 1.0)
        ),
        which_fn=lambda tool: tool if tool in tools else None,
        timeout_sec=2.0,
    )
    assert res["tool_statuses"]["ast_guard"] == "UNVERIFIED"
    assert "RuntimeError" in res["tool_diagnostics"]["ast_guard"]
    assert res["tool_statuses"]["ruff"] == "UNVERIFIED"
    assert "TimeoutExpired" in res["tool_diagnostics"]["ruff"]


@pytest.mark.integration
def test_sarif_parsers_pure_stdlib_isolated_import() -> None:
    code = (
        "import sys; sys.path.insert(0, " + repr(str(HUB_ROOT / "scripts")) + "); "
        "import _internal.nk_verify_engine.sarif_parsers as sp; "
        "import _internal.nk_verify_engine.sarif_normalizer as sn; "
        "import _internal.win32_2pc_engine as eng; "
        "import _internal.win32_2pc_engine.promoter as prom; "
        "import _internal.win32_2pc_engine.promoter_locks as pl; "
        "assert hasattr(sp, '_safe_int') and hasattr(sn, '_parse_gitleaks'); "
        "assert hasattr(eng, 'TwoPhaseCommitEngine') and hasattr(pl, '_apply_lock_co_swaps'); "
        "assert hasattr(prom, '_apply_lock_co_swaps') and 'pydantic' not in sys.modules; "
        "print('ISOLATED_OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-u", "-c", code],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "ISOLATED_OK"


_MULTI_DIFF = (
    "diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n"
    "@@ -1,2 +1,4 @@\n a = 1\n-b = 2\n+b = 3\n+c = 4\n+d = 5\n"
    "diff --git a/src/b.py b/src/b.py\n--- a/src/b.py\n+++ b/src/b.py\n"
    "@@ -1 +1,2 @@\n x = 1\n+y = 2\n\\ No newline at end of file\n"
)


@pytest.mark.fast
def test_lens_panel_decomposed_diff_hunk_counts_and_exclusions() -> None:
    parse_hc = lens_panel._parse_hunk_counts
    assert [parse_hc(h) for h in ("@@ -1,3 +2,4 @@", "@@ -1 +2 @@", "@@ -0,0 +1,2 @@", "bad")] == [
        (3, 4),
        (1, 1),
        (0, 2),
        None,
    ]
    blocks = lens_panel._split_file_blocks(_MULTI_DIFF)
    hdr, hunks = lens_panel._split_header_and_hunks(blocks[0])
    chunks = lens_panel.slice_unified_diff(_MULTI_DIFF, max_lines=5)
    assert (len(blocks), len(hdr), len(hunks), len(chunks) >= 3) == (2, 3, 1, True)
    assert all(ch["line_count"] <= 5 for ch in chunks)
    shuf = lens_panel.shuffle_diff_hunks
    assert shuf(_MULTI_DIFF, "seed") == shuf(_MULTI_DIFF, "seed")
    mem_md = (
        "| ID | Pattern | Scope | Reason | Date | Expires |\n|---|---|---|---|---|---|\n"
        "| FP-1 | sha-256 hash | scripts/ | digest | 2026-01-01 | 2099-12-31 |\n"
        "| FP-OLD | old pat | scripts/ | old | 2020-01-01 | 2020-01-02 |\n"
    )
    assert [e["id"] for e in lens_panel.parse_memories_exclusions(mem_md)] == ["FP-1"]
    cands = [
        {"id": "C1", "severity": "P1", "file": "a.py", "confidence": 90, "title": "bug"},
        {"id": "C4", "severity": "P2", "file": "a.py", "confidence": 90, "title": "bad_st"},
    ]
    verds = [
        {"id": "C1", "status": "DISPROVED", "confidence": 95},
        {"id": "C4", "status": "UNKNOWN_ST", "confidence": 90},
    ]
    scored = lens_panel.filter_and_score_findings(cands, verds, memories_text=mem_md)
    assert [f["id"] for f in scored["verified_findings"]] == ["C4"]


@pytest.mark.fast
def test_dynamic_probes_js_option_terminator_and_mutants(tmp_path: Path) -> None:
    assert dynamic_probes.parse_diff_added_lines(_MULTI_DIFF) == {
        "src/a.py": [2, 3, 4],
        "src/b.py": [2],
    }
    consume = dynamic_probes._consume_hunk_body_line
    added_map: Dict[str, set[int]] = {}
    assert consume("", "a.py", 5, 2, 2, added_map) == (True, 6, 1, 1)
    assert consume("meta", "a.py", 5, 2, 2, added_map) == (False, 5, 2, 2)
    tree = ast.parse("@given(x=1)\ndef test_p(x):\n    pass\ndef pure_ok(a):\n    return a + 1\n")
    capped: List[Dict[str, Any]] = [{} for _ in range(dynamic_probes._MAX_PBT_CANDIDATES)]
    assert dynamic_probes._scan_pbt_tree(tree, "src/p.py", capped) == (1, 1)
    assert len(capped) == dynamic_probes._MAX_PBT_CANDIDATES
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "-dash.js").write_text("const x = 1;\n", encoding="utf-8")
    seen_cmds: List[List[str]] = []

    def _rec_sub(cmd: List[str], *, cwd: str) -> SimpleNamespace:
        seen_cmds.append(list(cmd))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    js_probe = dynamic_probes.run_js_linter_probe
    for mode in ("eslint", "node_check"):
        js_probe(
            tmp_path,
            ["src/-dash.js"],
            policy_pack={"js_linter": mode},
            which_fn=lambda t: t,
            run_sub_fn=_rec_sub,
        )
    assert seen_cmds == [
        ["eslint", "--format", "json", "--", "src/-dash.js"],
        ["node", "--check", "--", "src/-dash.js"],
    ]
    with pytest.raises(TypeError, match="unexpected keyword"):
        dynamic_probes.run_dynamic_probes(tmp_path, unknown_opt=1)


@pytest.mark.fast
def test_fi_h2_prepare_and_shadow_swap_unlink_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target, wal_dir = tmp_path / "prod.json", tmp_path / "wal"
    target.write_text('{"ok": true}\n', encoding="utf-8")
    engine = TwoPhaseCommitEngine(wal_manager=WriteAheadLogManager(wal_dir=wal_dir))
    with monkeypatch.context() as mp:
        mp.setattr(os, "fsync", lambda _fd: (_ for _ in ()).throw(OSError("mid-write io")))
        with pytest.raises(OSError, match="mid-write io"):
            engine.prepare(target, '{"new": 1}\n')
    assert (list(tmp_path.glob(".staging_*")), target.read_text(encoding="utf-8")) == (
        [],
        '{"ok": true}\n',
    )
    with monkeypatch.context() as mp:
        mp.setattr(
            engine.wal, "write_wal", lambda **_kw: (_ for _ in ()).throw(OSError("wal full"))
        )
        with pytest.raises(OSError, match="wal full"):
            engine.prepare(target, '{"new": 2}\n')
    assert (list(tmp_path.glob(".staging_*")), list(wal_dir.glob("*.tmp"))) == ([], [])
    src_f, dst_f, sh_f, old_f = (
        tmp_path / n for n in ("src.txt", "dst.txt", "shadow.tmp", "old.tmp")
    )
    src_f.write_text("new_val", encoding="utf-8")
    dst_f.write_text("old_val", encoding="utf-8")
    orig_unlink = Path.unlink

    def _deny_old_unlink(self_p: Path, *a: Any, **kw: Any) -> None:
        if self_p == old_f:
            raise PermissionError("locked backup")
        orig_unlink(self_p, *a, **kw)

    monkeypatch.setattr(Path, "unlink", _deny_old_unlink)
    assert TwoPhaseCommitEngine._attempt_shadow_swap_once(src_f, dst_f, sh_f, old_f) is True
    assert dst_f.read_text(encoding="utf-8") == "new_val"


@pytest.mark.fast
def test_fi_h2_promoter_dry_run_mutex_rollback_and_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _seed_repo(tmp_path / "pc_repo")
    stg_ok = repo / ".staging" / "note.txt"
    stg_ok.parent.mkdir(parents=True, exist_ok=True)
    stg_ok.write_text("hello\n", encoding="utf-8")
    called_rec: List[bool] = []
    with monkeypatch.context() as mp:
        mp.setattr(
            promoter,
            "_recover_multi_batches_fail_closed",
            lambda *_a: called_rec.append(True) or set(),
        )
        dr = promoter.promote_staging_to_production(
            repo_root=repo, dry_run=True, cleanup_staging=False
        )
    assert (dr["status"], called_rec) == ("DRY_RUN_OK", [])
    stg_ok.unlink()

    rolled: List[bool] = []
    lp = repo / "nk_tracking" / "oracle_lock.json"
    entry = ("oracle_lock.json", "nk_tracking/oracle_lock.json", lp, b"{}", "0" * 64)
    acq_name = "acquire_sorted_oracle_mutexes"
    with monkeypatch.context() as mp:
        mp.setattr(
            promoter, acq_name, lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("mutex boom"))
        )
        with pytest.raises(TwoPhaseCommitError, match="mutex boom"):
            promoter._apply_lock_co_swaps(
                TwoPhaseCommitEngine(), repo, [entry], lambda: rolled.append(True)
            )
    assert rolled == [True]

    dual_stub = SimpleNamespace(acquire_sorted_oracle_mutexes=lambda *_a: "dual_hit")
    with monkeypatch.context() as mp:
        mp.setitem(sys.modules, "scripts._internal.win32_2pc_engine.promoter", dual_stub)
        assert (
            promoter._prom_attr(acq_name, promoter.acquire_sorted_oracle_mutexes)
            is dual_stub.acquire_sorted_oracle_mutexes
        )

    locked_file = tmp_path / "locked.txt"
    locked_file.write_text("original", encoding="utf-8")
    acquired, release = threading.Event(), threading.Event()

    def _holder() -> None:
        with Win32NamedMutex(locked_file, timeout_ms=2000):
            acquired.set()
            release.wait(timeout=3.0)

    t = threading.Thread(target=_holder)
    t.start()
    try:
        assert acquired.wait(timeout=2.0)
        wal_eng = TwoPhaseCommitEngine(
            wal_manager=WriteAheadLogManager(wal_dir=tmp_path / "wal_to")
        )
        with pytest.raises(Win32LockTimeoutError):
            wal_eng.atomic_write(locked_file, "blocked", timeout_ms=0)
        assert locked_file.read_text(encoding="utf-8") == "original"
    finally:
        release.set()
        t.join(timeout=3.0)


@pytest.mark.fast
def test_temp_gc_locked_dedup_wal_bucket_and_external_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_ts, cutoff = time.time() - 7200.0, time.time() - 60.0
    wal_dir = tmp_path / "nk_2pc_wal"
    wal_dir.mkdir()
    for name, is_dir, ts_val in (
        ("quarantine", True, old_ts),
        ("prot12", True, old_ts),
        ("stale_ok", True, old_ts),
        ("fresh_d", True, time.time()),
        ("flat.wal", False, old_ts),
    ):
        item_p = wal_dir / name
        item_p.mkdir() if is_dir else item_p.write_text("x", encoding="utf-8")
        os.utime(item_p, (ts_val, ts_val))
    with os.scandir(wal_dir) as it:
        elig = [
            ent.name for ent in it if temp_gc._eligible_wal_bucket_path(ent, {"prot12"}, cutoff)
        ]
    assert elig == ["stale_ok"]

    root_gc = tmp_path / "gc_tmp"
    for rel in ("nk_g1_fast_vtpl_lock1", "nk_canary_preswap/sub1"):
        (root_gc / rel).mkdir(parents=True)
        os.utime(root_gc / rel, (old_ts, old_ts))
    monkeypatch.setattr(temp_gc, "safe_remove_dir", lambda dp: dp.name != "nk_g1_fast_vtpl_lock1")
    locked_list: List[str] = []
    temp_gc._run_orphan_categories(
        root_gc, cutoff, set(), 10, None, [0, 0], skipped_locked=locked_list
    )
    assert locked_list.count("nk_g1_fast_vtpl_lock1") == 1
    assert preflight_ssot._pick_metric_num({"a": True}, {"a": {"value": 5}}, ("a",)) == 5.0
    assert preflight_ssot._pick_metric_num({}, {}, ("a",)) is None
    chk_ext = preflight_ssot._check_external_app_baseline
    assert chk_ext({"total_tests": 10, "failed_tests": 0, "pass_rate": 100.0}, {})["passed"] is True
    assert (
        chk_ext({"total_tests": 10, "failed_tests": 1, "pass_rate": 100.0}, {})["passed"] is False
    )
    assert chk_ext({"total_tests": 0, "failed_tests": 0, "pass_rate": 100.0}, {})["passed"] is False


@pytest.mark.fast
def test_fi_h4_baseline_nonfinite_and_fast_cache_mutants(tmp_path: Path) -> None:
    repo = _seed_repo(tmp_path / "fi_h4_bl", with_baseline=False)
    bl_path = repo / "nk_tracking" / "quality_baseline.json"
    boot = NKSessionBootstrap(workspace_root=repo, conversation_id="cid_h4")
    checker = SimpleNamespace(
        workspace_root=repo,
        baseline_file=bl_path,
        stage_dir=repo / ".staging",
        _get_expected_skills_count=lambda: 6,
    )
    assert preflight_ssot.verify_baseline(boot)["status"] == "MISSING"
    assert preflight_ssot.check_baseline_alignment(checker)["status"] == "MISSING"
    both_corrupt = (
        b"{bad",
        b"\xff\xfe",
        b"[1]",
        b'{"metrics":"bad"}',
        b'{"schema_version":"5.0","metrics":{"unit_tests_pass_pct":null}}',
        b'{"schema_version":"5.0","metrics":{"unit_tests_pass_pct":true}}',
        b'{"schema_version":"5.0","metrics":{"unit_tests_pass_pct":"bad"}}',
        b'{"schema_version":"5.0","metrics":{"unit_tests_pass_pct":1e309,"unit_tests_total":10}}',
        b'{"schema_version":"5.0","metrics":{"unit_tests_pass_pct":-1e309,"unit_tests_total":10}}',
    )
    for raw in both_corrupt:
        bl_path.write_bytes(raw)
        boot._cached_baseline_stat = None
        assert preflight_ssot.verify_baseline(boot)["status"] == "CORRUPTED"
        assert preflight_ssot.check_baseline_alignment(checker)["status"] == "CORRUPTED"
        assert bl_path.read_bytes() == raw
    bl_path.write_bytes(
        b'{"schema_version":"5.0","metrics":{"unit_tests_pass_pct":100,"unit_tests_total":1e309}}'
    )
    boot._cached_baseline_stat = None
    assert preflight_ssot.verify_baseline(boot)["status"] == "CORRUPTED"
    bl_path.write_bytes(b'{"schema_version":"5.0","metrics":{}}')
    assert preflight_ssot.check_baseline_alignment(checker)["passed"] is False

    boot.state_file.write_text("[1,2]", encoding="utf-8")
    boot._MEMORY_CACHE.clear()
    assert boot._load_fast_cache() is None
    stale_j = json.dumps({"workspace_root": str(repo), "timestamp_epoch": 1.0})
    boot.state_file.write_text(stale_j, encoding="utf-8")
    assert boot._load_fast_cache() is None
    valid_j = json.dumps(
        {"workspace_root": str(repo), "timestamp_epoch": time.time(), "checks": {"k": "v"}}
    )
    boot.state_file.write_text(valid_j, encoding="utf-8")
    hit = boot._load_fast_cache()
    assert hit is not None
    assert hit["checks"]["k"] == "v"
    hit["checks"]["k"] = "mutated"
    assert boot._MEMORY_CACHE[boot._cache_mem_key]["checks"]["k"] == "v"


@pytest.mark.fast
def test_fi_h4_anchor_u2028_rotation_bounds_cli_forward_and_v2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _seed_repo(tmp_path / "fi_h4_anc", with_baseline=True)
    anc = repo / "nk_tracking" / "anchor" / "session_anchor.jsonl"
    assert resume_from_anchor(root=repo)["gate_status"] == "MISSING"

    import _internal.nk_session_handoff as sh_pkg

    u_rec = '{"event":"fsm_checkpoint","turn":1,"msg":"a\u2028b"}'
    anc.write_bytes(b"\xef\xbb\xbf" + u_rec.encode("utf-8"))
    _write_anchor_line_with_rotation(
        anc, '{"event":"fsm_checkpoint","turn":2}', max_lines=1, max_bytes=4096
    )
    arch_p = anc.parent / "archive" / "session_anchor_archive.jsonl"
    assert json.loads(arch_p.read_text(encoding="utf-8").strip())["msg"] == "a\u2028b"
    with monkeypatch.context() as mp:
        mp.setattr(sh_pkg, "is_reparse_entry", lambda p: p == anc)
        with pytest.raises(OSError, match="Reparse"):
            _write_anchor_line_with_rotation(anc, '{"event":"fsm_checkpoint","turn":3}')
    assert _select_rotated_anchor_lines(["aa", "bb"], 3, 1, 100) == (["aa", "bb"], [])
    assert _select_rotated_anchor_lines(["aa", "bb", "cc"], 3, 3, 9) == (["aa"], ["bb", "cc"])
    assert _select_rotated_anchor_lines(["aa", "bb", "cc"], 3, 3, 8) == (["aa", "bb"], ["cc"])
    anc.write_text("[1,2]\n", encoding="utf-8")
    assert handoff_verify._read_anchor_tail_cid(anc) == (None, True)
    anc.write_text('{"conversation_id":"cid_tail_1"}\n', encoding="utf-8")
    assert handoff_verify._read_anchor_tail_cid(anc) == ("cid_tail_1", False)
    with monkeypatch.context() as mp:
        mp.setattr(
            handoff_cli,
            "generate_active_context_view",
            lambda **_kw: {"passed": True, "hooked": "yes"},
        )
        rc_fwd = handoff_cli.main(["--root", str(repo), "--generate-active-context", "--dry-run"])
    assert (rc_fwd, json.loads(capsys.readouterr().out).get("hooked")) == (0, "yes")
    with pytest.raises(ValueError, match="Mode handoff v2"):
        handoff_engine.serialize_handoff_v2(repo, repo, mode="INVALID_MODE")
    v2 = handoff_engine.serialize_handoff_v2(
        repo, repo, mode="PASSIVE_STANDBY", conversation_id="cid_v2"
    )
    assert (v2["envelope"]["schema_version"], len(v2["envelope"]["envelope_sha256"])) == (
        "2.0.0",
        64,
    )
