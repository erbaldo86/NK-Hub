# [ROLE]: Zero-Mock branch tests for root facades (doctor, mutation gate, bootstrap, inline, boot).
"""Zero-Mock unit and branch tests for root_scripts facades and inline helpers."""

from __future__ import annotations

import io
import json
import sys
import time
import types
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast


def _ensure_scripts_path() -> Path:
    for anc in Path(__file__).resolve().parents:
        cand = anc / "scripts"
        if (cand / "_internal").is_dir():
            s = str(cand)
            if s not in sys.path:
                sys.path.insert(0, s)
            return anc
    raise RuntimeError("NK_Hub root not found")


_HUB_ROOT = _ensure_scripts_path()

import _boot as boot_mod
import _hook_inline_helpers as hih
import builder_mutation_gate as bmg
import nk_appsec_doctor as doc
import nk_session_bootstrap as nsb
from _internal.nk_common.lane_registry import register_lane


def test_boot_resolve_prod_scripts_dir_and_prepend(tmp_path: Path) -> None:
    prod_f = tmp_path / "scripts" / "cli.py"
    prod_f.parent.mkdir(parents=True)
    prod_f.write_text("", encoding="utf-8")
    assert boot_mod.resolve_prod_scripts_dir(str(prod_f))[2] is False

    stg_f = tmp_path / ".staging" / "scripts" / "cli.py"
    stg_f.parent.mkdir(parents=True)
    stg_f.write_text("", encoding="utf-8")
    _, prod_d, is_stg = boot_mod.resolve_prod_scripts_dir(str(stg_f))
    assert (is_stg, Path(prod_d).name) == (True, "scripts")

    lane_f = tmp_path / ".staging" / "lanes" / "l1" / "scripts" / "cli.py"
    lane_f.parent.mkdir(parents=True)
    lane_f.write_text("", encoding="utf-8")
    _, prod_l, is_lane = boot_mod.resolve_prod_scripts_dir(str(lane_f))
    assert (is_lane, Path(prod_l).name) == (True, "scripts")

    pkg = types.SimpleNamespace(__path__=["a", "b"])
    boot_mod._prepend_pkg_path(pkg, "b")
    assert pkg.__path__ == ["b", "a"]


def test_appsec_doctor_check_windows_wsl_and_posix(capsys: pytest.CaptureFixture[str]) -> None:
    def _which_win(name: str) -> str | None:
        return {"bandit": "/b/bandit", "wsl": "/w/wsl.exe", "winget": "/w/winget.exe"}.get(name)

    def _run_ok(_cmd: list[str], **_kw: object) -> object:
        return types.SimpleNamespace(returncode=0, stdout=b"/home/u/.local/bin/semgrep\n")

    rep_win = doc.check_appsec_environment(
        which_fn=_which_win, os_name="nt", run_fn=_run_ok, wsl_distro_check_fn=lambda _w: True
    )
    assert rep_win["core"]["semgrep"]["path"] == "wsl:/home/u/.local/bin/semgrep"
    assert "gitleaks" in rep_win["missing_core"]
    assert "NK AppSec Doctor" in doc.format_doctor_table(rep_win)

    rep_no_wsl = doc.check_appsec_environment(
        which_fn=lambda _n: None, os_name="nt", run_fn=_run_ok, wsl_distro_check_fn=lambda _w: False
    )
    assert rep_no_wsl["core"]["semgrep"]["reason"] == "UNSUPPORTED_OS_WINDOWS"
    assert rep_no_wsl["status"] == "UNVERIFIED"

    rep_posix = doc.check_appsec_environment(
        which_fn=lambda n: (
            f"/usr/bin/{n}" if n in ("bandit", "pip-audit", "gitleaks", "semgrep") else None
        ),
        os_name="posix",
        run_fn=_run_ok,
    )
    assert rep_posix["status"] == "PASS"
    assert rep_posix["passed"] is True
    assert (
        doc.main(["--check", "--json"], which_fn=lambda _n: None, os_name="posix", run_fn=_run_ok)
        == 0
    )
    assert "missing_core" in json.loads(capsys.readouterr().out)


def test_appsec_doctor_install_blocked_dry_run_and_execute(
    capsys: pytest.CaptureFixture[str],
) -> None:
    rep = doc.check_appsec_environment(
        which_fn=lambda n: "/w/winget.exe" if n == "winget" else None,
        os_name="nt",
        run_fn=lambda *_a, **_kw: types.SimpleNamespace(returncode=1, stdout=b""),
        wsl_distro_check_fn=lambda _w: False,
    )
    blk = doc.install_appsec_tools(
        rep, confirm_install=False, dry_run=False, isatty_fn=lambda: False
    )
    assert (blk["status"], blk["exit_code"]) == ("BLOCKED", 2)

    dry = doc.install_appsec_tools(
        rep,
        confirm_install=False,
        dry_run=True,
        which_fn=lambda n: "/w/winget.exe" if n == "winget" else None,
    )
    assert (dry["status"], len(dry["planned_commands"]) >= 2) == ("DRY_RUN", True)

    ran_ok = doc.install_appsec_tools(
        rep,
        confirm_install=True,
        dry_run=False,
        which_fn=lambda n: "/w/winget.exe" if n == "winget" else None,
        run_fn=lambda *_a, **_kw: types.SimpleNamespace(returncode=0),
        isatty_fn=lambda: True,
    )
    assert ran_ok["status"] == "UNVERIFIED" and len(ran_ok["executed"]) >= 2

    ran_fail = doc.install_appsec_tools(
        {"os": "posix", "missing_core": ["semgrep"], "core": {"semgrep": {}}},
        confirm_install=True,
        dry_run=False,
        which_fn=lambda _n: None,
        run_fn=lambda *_a, **_kw: (_ for _ in ()).throw(OSError("boom")),
        isatty_fn=lambda: True,
    )
    assert (ran_fail["status"], ran_fail["exit_code"]) == ("FAIL", 1)

    rc_strict = doc.main(["--check", "--strict"], which_fn=lambda _n: None, os_name="posix")
    assert rc_strict == 1 and "NK AppSec Doctor" in capsys.readouterr().out
    rc_inst = doc.main(
        ["--install", "--dry-run"],
        which_fn=lambda _n: None,
        os_name="posix",
        isatty_fn=lambda: False,
    )
    assert rc_inst == 0 and "Installazione: DRY_RUN" in capsys.readouterr().out


def test_builder_mutation_gate_parser_discovery_and_aggregation(tmp_path: Path) -> None:
    parser = bmg._build_cli_parser()
    ns = parser.parse_args(["--diff-aware", "--workspace-root", str(tmp_path), "--json"])
    assert (ns.diff_aware, ns.json) == (True, True)
    assert bmg._expand_test_targets(["a.py, b.py", " c.py "]) == ["a.py", "b.py", "c.py"]
    assert "MutantOutcome" in dir(bmg)
    with pytest.raises(AttributeError):
        getattr(bmg, "NoSuchAttr_XYZ")

    stg = tmp_path / ".staging"
    (stg / "scripts").mkdir(parents=True)
    (stg / "lanes" / "l1").mkdir(parents=True)
    (stg / "tests").mkdir(parents=True)
    (stg / "scripts" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (stg / "lanes" / "l1" / "skip.py").write_text("y = 2\n", encoding="utf-8")
    (stg / "tests" / "test_a.py").write_text("def test_x(): pass\n", encoding="utf-8")

    assert bmg._discover_staged_python_targets(stg, None) == ["scripts/a.py"]
    assert bmg._discover_fallback_tests(tmp_path, stg) == ["tests/test_a.py"]

    r1 = types.SimpleNamespace(
        status="PASS",
        passed=True,
        baseline_passed=True,
        target_file="a.py",
        touched_functions=["f1"],
        mutants_total=5,
        mutants_killed=4,
        mutants_survived=1,
        mutants_timed_out=0,
        mutants_crashed=0,
        budget_exhausted=False,
        outcomes=[],
    )
    r2 = types.SimpleNamespace(
        status="UNMEASURED",
        passed=False,
        baseline_passed=True,
        target_file="c.py",
        touched_functions=[],
        mutants_total=0,
        mutants_killed=0,
        mutants_survived=0,
        mutants_timed_out=0,
        mutants_crashed=0,
        budget_exhausted=False,
        outcomes=[],
    )
    assert bmg._is_const_only_unmeasured(r2) is True
    agg = bmg._collect_aggregated_metrics([r1, r2], 0.80)
    assert (agg["status"], agg["passed"], agg["kill_rate"]) == ("PASS", True, 0.8)


def test_builder_mutation_gate_diff_aware_empty_and_out_map(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "bmg.key"))
    repo = tmp_path / "repo"
    (repo / ".staging").mkdir(parents=True)
    ns = bmg._build_cli_parser().parse_args(
        [
            "--diff-aware",
            "--workspace-root",
            str(repo),
            "--per-mutant-timeout",
            "5",
            "--total-budget",
            "15",
        ]
    )
    kw: dict[str, object] = {}
    bmg._apply_gate_timeout_kwargs(kw, ns)
    bmg._apply_pool_kwargs(kw, "pool_obj", {})
    assert kw["per_mutant_timeout"] == 5.0 and kw["total_budget_sec"] == 15.0

    rep = bmg._run_diff_aware_gate(None, ns)
    assert rep.passed is True and rep.status == "PASS"
    out_p = tmp_path / "rep_out.json"
    bmg._write_out_map(str(out_p), rep)
    assert json.loads(out_p.read_text(encoding="utf-8"))["status"] == "PASS"


def test_nk_session_bootstrap_helpers_and_human_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    parser = nsb._build_bootstrap_parser()
    ns = parser.parse_args(["--json", "--preflight", "check", "--check-only"])
    assert (ns.json, ns.preflight, ns.check_only) == (True, "check", True)
    assert "NKSessionBootstrap" in dir(nsb)
    with pytest.raises(AttributeError):
        getattr(nsb, "NoSuchBootstrapAttr_XYZ")
    assert nsb.get_canonical_repo_batch_mutex_name(tmp_path).startswith("Global\\NK_RepoBatchLock_")

    assert nsb._first_str_value({"a": " ", "b": " ok "}, ("a", "b")) == "ok"
    old_stdin = sys.stdin
    try:
        sys.stdin = io.StringIO('{"conversationId": "c1", "transcriptPath": "/t", "prompt": "hi"}')
        assert nsb._read_hook_stdin_fields(None, None, None) == ("c1", "/t", "hi")
    finally:
        sys.stdin = old_stdin

    sample = {
        "status": "PASS",
        "duration_ms": 12.3,
        "onboarding_bypass": "ONBOARDING_BYPASS_VERIFIED",
        "staging_dirty_warning": True,
        "issues": ["minor note"],
        "checks": {
            "project_isolation": {"passed": True, "details": "ok"},
            "wal_hygiene": {"passed": True, "details": "ok"},
            "context_sentry": {"status": "GREEN", "details": "ok"},
            "handoff_verify": {"status": "PASS", "provenance": "local", "cache_mode": "hit"},
        },
    }
    rc = nsb._emit_bootstrap_result(types.SimpleNamespace(json=False, hook=False), sample)
    out = capsys.readouterr().out
    assert rc == 0 and "[BOOTSTRAP: PASS" in out and "[HANDOFF_VERIFY: PASS" in out
    assert (
        nsb._emit_bootstrap_result(types.SimpleNamespace(json=True, hook=False), {"status": "FAIL"})
        == 1
    )
    capsys.readouterr()


def test_hook_inline_helpers_stg_lane_and_stop_logic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "la"))
    monkeypatch.setenv("NK_PARALLEL_DIR", str(tmp_path / "par"))
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "hooks"))
    monkeypatch.setenv(
        "NK_REPORT_SIGNING_HMAC_KEY_PATH",
        str(tmp_path / "la" / "nk_hub" / "report_signing_hmac.key"),
    )
    monkeypatch.delenv("NK_HOOK_DEBUG", raising=False)
    monkeypatch.delenv("NK_AUTONOMOUS_QUEUE_PATH", raising=False)

    repo = tmp_path / "repo"
    repo.mkdir()
    register_lane(repo, "lane_inl", owner_cid="cid_inl")

    lane_p = str(repo / ".staging" / "lanes" / "lane_inl" / "a.py")
    assert hih._inline_stg_target({"Path": lane_p}, ("Path",), (".env",)) == lane_p
    assert (
        hih._inline_stg_target(
            {"Path": str(repo / ".staging" / "lanes" / "l" / ".env")}, ("Path",), (".env",)
        )
        is None
    )
    assert (
        hih._inline_stg_target({"Path": str(repo / "scripts" / "a.py")}, ("Path",), (".env",))
        is None
    )
    assert hih._inline_verify_lane_hmac(str(repo), "lane_inl", "cid_inl") is True
    assert hih._inline_verify_lane_hmac(str(repo), "lane_inl", "cid_other") is False
    assert hih._inline_verify_lane_hmac(str(repo), "lane_inl", "default_bad") is False


def test_hook_inline_helpers_queues_thresholds_and_idle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hdir = tmp_path / "nk_hooks"
    hdir.mkdir()
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(hdir))
    monkeypatch.delenv("NK_HOOK_DEBUG", raising=False)
    monkeypatch.delenv("NK_AUTONOMOUS_QUEUE_PATH", raising=False)
    monkeypatch.delenv("NK_CONVERSATION_ID", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)

    assert hih._inline_stop_hdir() == str(hdir)
    qdir = tmp_path / "qdir"
    qdir.mkdir()
    (qdir / "done.json").write_text('{"status": "COMPLETED"}', encoding="utf-8")
    assert hih._inline_qdir_busy(str(qdir), "cid1") is False
    (qdir / "active.json").write_text('{"status": "RUNNING"}', encoding="utf-8")
    assert hih._inline_qdir_busy(str(qdir), "cid1") is True
    (qdir / "STOP_QUEUE").write_text("", encoding="utf-8")
    assert hih._inline_qdir_busy(str(qdir), "cid1") is False

    aq = tmp_path / "active_queue.json"
    aq.write_text('{"status": "RUNNING", "worker_cids": {"cid1": 1}}', encoding="utf-8")
    assert hih._inline_active_queue_has_worker(str(aq), "cid1") is True

    (hdir / "acs_thresholds_cache.json").write_text(
        json.dumps(
            {
                "doc": {
                    "profiles": {
                        "generation": {
                            "autonomous_context_shield": {"z1_tokens": 10000, "z2_steps": 50}
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    assert hih._inline_stop_thresholds(str(hdir)) == (10000, 50)
    assert hih._inline_stop_z0_ok(
        {"compaction_epoch": 1, "last_actual_tokens": 500, "steps": 5}, str(hdir)
    ) == (True, 1)
    assert hih._inline_stop_z0_ok({"is_z3": True}, str(hdir)) == (False, -1)

    tp = tmp_path / "transcript.jsonl"
    tp.write_text("{}\n", encoding="utf-8")
    st = tp.lstat()
    (hdir / "fastguard_cid1.json").write_text(
        json.dumps({"compaction_epoch": 1, "last_actual_tokens": 10, "steps": 1}), encoding="utf-8"
    )
    (hdir / "stop_ckpt_cid1.json").write_text(
        json.dumps({"epoch": 1, "size": st.st_size, "mtime_ns": st.st_mtime_ns, "z0_idle": True}),
        encoding="utf-8",
    )
    assert (
        hih._inline_stop_can_allow(
            {"transcriptPath": str(tp), "fullyIdle": "true"}, str(hdir), "cid1", False
        )
        is True
    )
    assert (
        hih._inline_stop_can_allow({"terminationReason": "USER_CANCELED"}, str(hdir), "cid1", False)
        is True
    )
    assert hih._inline_stop_eligible(["stop-evidence", "--event", "Stop"]) is True
    assert hih._inline_stop_cid(None, {}, str(_HUB_ROOT / "scripts"))[1] is True
    assert time.time() > 0
