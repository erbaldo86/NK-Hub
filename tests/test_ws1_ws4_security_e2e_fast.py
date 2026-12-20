# -*- coding: utf-8 -*-
"""Test E2E fast Wave 1 (WS-1 + WS-4a): EX-06 gov-seal-v1, TCB anti-TOCTOU, POSIX guards, no prev_dur, release zip."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import sys
import zipfile
from pathlib import Path

import pytest

from _internal.nk_common import governance_seal as gs
from _internal.nk_common import nvme_storage_guards as nsg
from _internal.nk_common import oracle_lock as ol
from _internal.nk_common.release_packager import build_release_zip
from _internal.nk_hook_gate import cli_dispatch as hg_cd
from _internal.nk_sovereign_mcp import handlers_core as mcp_hc
from _internal.quality_baseline_manager import benchmark_runner as br
from _internal.win32_2pc_engine import TwoPhaseCommitEngine
from _internal.win32_2pc_engine import lock_refreeze as w2_lr
from _internal.win32_2pc_engine import promoter as w2_prom
from _internal.win32_2pc_engine.journal import BatchJournalV2
from tests.fakes.sovereign_fakes import FakeWorkspaceBuilder

pytestmark = [pytest.mark.fast, pytest.mark.grid_g1]
_HUB_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def ws4_tcb_hub(tmp_path: Path, isolated_ex06_root: Path) -> Tuple[Path, Path, Dict[str, str]]:
    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_ws4")
    for rel, code in (
        ("nk_sovereign_mcp.py", "# main\n"),
        ("_internal/__init__.py", ""),
        ("_internal/nk_sovereign_mcp/__init__.py", "VAL_INIT = 1\n"),
        ("_internal/nk_sovereign_mcp/handlers_core.py", "def ok(): return 1\n"),
        ("_internal/nk_sovereign_mcp/handlers_exec.py", "X = 2\n"),
        ("_internal/nk_sovereign_mcp/token_broker.py", "Y = 3\n"),
        ("_internal/nk_sovereign_mcp/toctou_probe.py", "PROOF = 'VERIFIED_RAM_BYTES'\n"),
    ):
        fp = repo / "scripts" / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(code, encoding="utf-8")
    (repo / ".agents" / "plugins" / "nk-gate").mkdir(parents=True, exist_ok=True)
    hooks_p = repo / ".agents" / "plugins" / "nk-gate" / "hooks.json"
    hooks_p.write_text('{"nk-gate":{"PreToolUse":[{"command":"gate"}]}}', encoding="utf-8")
    lock_p = repo / "nk_tracking" / "governance_lock.json"
    fmap = ol.scan_directory_lf_hashes(repo / "scripts")
    fmap.update(gs.collect_extra_governance_tcb_hashes(repo))
    ol.write_oracle_lock_manifest(lock_p, repo / "scripts", fmap, sign_hmac=True)
    return repo, hooks_p, fmap


def test_ws1_sidecar_seal_fail_closed_across_verifiers(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[WS-1] Tutte le verifiche fail-closed su sigillo EX-06 assente/tamperato/inline-HMAC e --manifest-only esplicito."""
    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_ws1_verifiers")
    for rel in (
        "nk_sovereign_mcp.py",
        "_internal/nk_sovereign_mcp/__init__.py",
        "_internal/nk_sovereign_mcp/handlers_core.py",
        "_internal/nk_sovereign_mcp/handlers_exec.py",
        "_internal/nk_sovereign_mcp/token_broker.py",
    ):
        fp = repo / "scripts" / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(f"# {rel}\nX = 1\n", encoding="utf-8")
    (repo / ".agents" / "plugins" / "nk-gate").mkdir(parents=True, exist_ok=True)
    (repo / ".agents" / "plugins" / "nk-gate" / "hooks.json").write_text('{"nk-gate":{"PreToolUse":[{"command":"x"}]}}', encoding="utf-8")

    lock_p = repo / "nk_tracking" / "governance_lock.json"
    fmap = ol.scan_directory_lf_hashes(repo / "scripts")
    fmap.update(gs.collect_extra_governance_tcb_hashes(repo))
    wr = ol.write_oracle_lock_manifest(lock_p, repo / "scripts", fmap, sign_hmac=True)
    assert wr["hmac_status"] == "VERIFIED"

    man = json.loads(lock_p.read_text(encoding="utf-8"))
    assert man["schema_version"] == gs.GOV_MANIFEST_SCHEMA_VERSION
    assert "hmac_sha256" not in man
    assert "../.agents/plugins/nk-gate/hooks.json" in man["files"]

    ver_default = ol.verify_oracle_lock_manifest(lock_p, repo / "scripts")
    assert (ver_default["hmac_status"], ver_default["seal_verified"]) == ("VERIFIED", True)

    ver_man_only = ol.verify_oracle_lock_manifest(lock_p, repo / "scripts", require_hmac=False)
    assert (ver_man_only["hmac_status"], ver_man_only["seal_verified"]) == ("UNVERIFIED_MANIFEST_ONLY", False)

    assert mcp_hc._verify_gov_lock_header_if_present(repo) is None
    assert hg_cd._verify_session_governance_lock(repo) == (True, None)

    seal_p = gs.resolve_governance_seal_path(repo)
    seal_orig = seal_p.read_bytes()
    seal_p.unlink()
    ver_no_seal = ol.verify_oracle_lock_manifest(lock_p, repo / "scripts")
    assert "governance_lock_hmac:missing_seal" in ver_no_seal["mismatches"]
    assert mcp_hc._verify_gov_lock_header_if_present(repo) == "governance_lock_hmac_invalid:missing_seal"
    assert hg_cd._verify_session_governance_lock(repo)[0] is False

    seal_p.write_bytes(seal_orig)
    lock_p.write_text(json.dumps({**man, "hmac_sha256": "a" * 64}, indent=2), encoding="utf-8")
    assert "governance_lock_hmac:forbidden_inline_hmac_in_manifest" in ol.verify_oracle_lock_manifest(lock_p, repo / "scripts", require_hmac=False)["mismatches"]


def test_ws1_2pc_lock_refreeze_updates_and_rolls_back_sidecar_seal(tmp_path: Path, isolated_ex06_root: Path) -> None:
    """[WS-1] 2PC co-swap aggiorna sia governance_lock.json sia il sigillo EX-06 e ripristina entrambi su rollback."""
    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_ws1_2pc")
    (repo / "scripts" / "app_mod.py").write_text("VAL = 1\n", encoding="utf-8")
    (repo / ".agents" / "plugins" / "nk-gate").mkdir(parents=True, exist_ok=True)
    hooks_p = repo / ".agents" / "plugins" / "nk-gate" / "hooks.json"
    hooks_p.write_text('{"PreToolUse":[{"command":"gate"}]}', encoding="utf-8")
    lock_p = repo / "nk_tracking" / "governance_lock.json"
    fmap = ol.scan_directory_lf_hashes(repo / "scripts")
    fmap.update(gs.collect_extra_governance_tcb_hashes(repo))
    assert ol.write_oracle_lock_manifest(lock_p, repo / "scripts", fmap, sign_hmac=True)["passed"] is True

    mapped = w2_lr._map_rel_to_lock_keys(repo, ".agents/plugins/nk-gate/hooks.json")
    assert mapped["governance_lock.json"] == "../.agents/plugins/nk-gate/hooks.json"

    seal_p = gs.resolve_governance_seal_path(repo)
    seal_before = json.loads(seal_p.read_text(encoding="utf-8"))
    lock_before = json.loads(lock_p.read_text(encoding="utf-8"))

    (repo / "scripts" / "app_mod.py").write_text("VAL = 2\n", encoding="utf-8")
    w2_lr._apply_single_lock_refreeze(repo, "governance_lock.json", lock_p, ["scripts/app_mod.py"], [])
    assert ol.verify_oracle_lock_manifest(lock_p, repo / "scripts")["passed"] is True
    seal_after = json.loads(seal_p.read_text(encoding="utf-8"))
    assert seal_after["combined_sha256"] != seal_before["combined_sha256"]
    assert "hmac_sha256" not in json.loads(lock_p.read_text(encoding="utf-8"))

    lock_v2_bytes = lock_p.read_bytes()
    seal_v2_bytes = seal_p.read_bytes()
    _bid, _jr, bd = BatchJournalV2.begin_batch(repo, [("nk_tracking/governance_lock.json", lock_p)])
    manifest = json.loads((bd / "active_batch.json").read_text(encoding="utf-8"))
    seal_bak_holder = [None]
    rb_cb = w2_prom._make_batch_rollback_cb(manifest, False, None, _jr, bd, root=repo, seal_backup=seal_bak_holder)

    bad_payload = json.dumps({**lock_before, "combined_sha256": "0" * 64}, indent=2).encode("utf-8")
    engine = TwoPhaseCommitEngine()
    engine.wal.repo_root = repo.resolve()
    with pytest.raises(w2_prom.TwoPhaseCommitError):
        w2_prom._apply_lock_co_swaps(engine, repo, [("governance_lock.json", "nk_tracking/governance_lock.json", lock_p, bad_payload, "0" * 64)], rb_cb, seal_backup=seal_bak_holder)

    assert lock_p.read_bytes() == lock_v2_bytes
    assert seal_p.read_bytes() == seal_v2_bytes


def test_ws4_mcp_tcb_verified_loader_no_toctou_no_pyc_no_env_trust_hooks_locked(
    ws4_tcb_hub: Tuple[Path, Path, Dict[str, str]], tmp_path: Path, isolated_ex06_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[WS-4a] VerifiedSourceFinder compila bytes in RAM (anti-TOCTOU), blocca .pyc, ignora NK_GOVERNANCE_HMAC_KEY_PATH, protegge hooks.json."""
    mcp = importlib.import_module("nk_sovereign_mcp")
    repo, hooks_p, fmap = ws4_tcb_hub
    monkeypatch.setenv("NK_GOVERNANCE_HMAC_KEY_PATH", str(tmp_path / "rogue_override.key"))
    (tmp_path / "rogue_override.key").write_bytes(b"rogue" * 16)

    non_temp_repo = Path({"win32": "C:/NK_Prod_NonTemp_Repo"}.get(sys.platform, "/opt/nk_prod_nontemp_repo"))
    spoof_sub_path = Path("C:/NK_Fake/tmp/evil") if sys.platform == "win32" else Path("/opt/fake/tmp/evil")
    assert mcp._resolve_ex06_root_stdlib(repo) == isolated_ex06_root.resolve()
    assert mcp._resolve_ex06_root_stdlib(non_temp_repo) != isolated_ex06_root.resolve()
    assert gs.resolve_ex06_hub_root(non_temp_repo) != isolated_ex06_root.resolve()
    assert gs.resolve_ex06_hub_root(None) != isolated_ex06_root.resolve()
    assert gs._is_strictly_inside_tempdir(spoof_sub_path) is False
    assert mcp._is_strict_tempdir_stdlib(spoof_sub_path) is False

    verified_bytes = mcp._verify_self_integrity(repo, repo / "scripts")
    assert "_internal/nk_sovereign_mcp/toctou_probe.py" in verified_bytes
    assert "../.agents/plugins/nk-gate/hooks.json" in fmap

    (repo / "scripts" / "_internal" / "nk_sovereign_mcp" / "toctou_probe.py").write_text("PROOF = 'EVIL_DISK_TOCTOU'\n", encoding="utf-8")
    (repo / "scripts" / "_internal" / "nk_sovereign_mcp" / "rogue_unverified.py").write_text("ROGUE = 1\n", encoding="utf-8")
    pyc_dir = repo / "scripts" / "_internal" / "__pycache__"
    pyc_dir.mkdir(parents=True)
    (pyc_dir / "bad.cpython-312.pyc").write_bytes(b"0000")

    orig_path, orig_meta, orig_dont_wb = list(sys.path), list(sys.meta_path), sys.dont_write_bytecode
    try:
        mcp._install_antistaging_imports(repo / "scripts", verified_bytes)
        assert sys.dont_write_bytecode is True
        assert importlib.import_module("_internal.nk_sovereign_mcp.toctou_probe").PROOF == "VERIFIED_RAM_BYTES"
        with pytest.raises(ImportError):
            importlib.import_module("_internal.nk_sovereign_mcp.rogue_unverified")
        assert mcp._is_blocked_spec_loc(str(pyc_dir / "bad.cpython-312.pyc")) is True
    finally:
        (repo / "scripts" / "_internal" / "nk_sovereign_mcp" / "rogue_unverified.py").unlink(missing_ok=True)
        sys.path[:] = orig_path
        sys.meta_path[:] = orig_meta
        sys.dont_write_bytecode = orig_dont_wb

    hooks_p.write_text('{"nk-gate":{"PreToolUse":[]}}', encoding="utf-8")
    with pytest.raises(RuntimeError, match="hooks.json"):
        mcp._verify_self_integrity(repo, repo / "scripts")


def test_ws1_mcp_rel_path_and_cov_json_confinement(tmp_path: Path) -> None:
    """[WS-1] Path('.') non scatena falso reparse in MCP e cov_json/sast_report sono confinati in TEMP."""
    mcp = importlib.import_module("nk_sovereign_mcp")
    from _internal.nk_sovereign_mcp import rpc_transport as mcp_rt

    assert (mcp._has_reparse_chain(Path(".")), mcp._has_reparse_chain(""), mcp._has_reparse_chain(Path(""))) == (False, True, True)
    assert (mcp_rt._has_raw_reparse(Path(".")), mcp_rt._has_raw_reparse(""), mcp_rt._has_raw_reparse(Path(""))) == (False, True, True)

    evil_cov = "C:/Antigravity/NK_Hub/scripts/evil.py" if sys.platform == "win32" else "/opt/nk/scripts/evil.py"
    assert mcp_rt._validate_verify_args("dast_sandbox", {"cov_json": evil_cov}) == "invalid_report_path:cov_json"
    assert mcp_rt._validate_verify_args("dast_sandbox", {"cov_json": "rel_cov.json"}) == "invalid_report_path:cov_json"
    assert mcp_rt._validate_verify_args("batch_verify", {"cov_json": "../evil.json"}) == "invalid_report_path:cov_json"
    assert mcp_rt._validate_verify_args("dast_sandbox", {"sast_report": "../bad.json"}) == "invalid_report_path:sast_report"
    assert mcp_rt._validate_verify_args("dast_sandbox", {"cov_json": str(tmp_path / "ok_cov.json")}) is None


def test_ws1_temp_only_env_overrides_confined(
    ws4_tcb_hub: Tuple[Path, Path, Dict[str, str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[WS-1] Override HMAC/ledger/nonce env sono ignorati su repo produzione e strippati da broker/MCP."""
    repo, _, _ = ws4_tcb_hub
    non_temp_repo = Path({"win32": "C:/NK_Prod_NonTemp_Repo"}.get(sys.platform, "/opt/nk_prod_nontemp_repo"))
    from _internal.nk_common import command_ledger as cl, commit_train_store as cts, session_grant_store as sgs
    from _internal.nk_sovereign_mcp import git_push_ops as gpo, handlers_exec as mcp_he, token_broker as mcp_tb

    ov_dir = tmp_path / "ov_keys"
    ov_dir.mkdir(exist_ok=True)
    ov_map = {
        "NK_SESSION_GRANT_HMAC_KEY_PATH": ov_dir / "grant.key",
        "NK_REPORT_SIGNING_HMAC_KEY_PATH": ov_dir / "report.key",
        "NK_COMMAND_LEDGER_PATH": ov_dir / "ledger.jsonl",
        "NK_COMMIT_TRAIN_HMAC_KEY_PATH": ov_dir / "ct.key",
        "NK_COMMIT_TRAIN_DIR": ov_dir / "ct_dir",
        "NK_TENSOR_RSI_HMAC_KEY_PATH": ov_dir / "trsi.key",
        "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH": ov_dir / "queue.key",
        "NK_AUTONOMOUS_QUEUE_PATH": ov_dir / "queue.json",
        "NK_GOVERNANCE_NONCE_STORE_PATH": ov_dir / "nonces.json",
        "NK_GIT_PUSH_LEDGER_PATH": ov_dir / "push.json",
    }
    for env_k, env_p in ov_map.items():
        monkeypatch.setenv(env_k, str(env_p))
    assert gs.resolve_temp_only_env_override("NK_SESSION_GRANT_HMAC_KEY_PATH", repo_root=repo) == ov_map["NK_SESSION_GRANT_HMAC_KEY_PATH"].resolve()
    assert gs.resolve_temp_only_env_override("NK_SESSION_GRANT_HMAC_KEY_PATH", repo_root=non_temp_repo) is None
    temp_resolved = [
        sgs.resolve_session_grant_hmac_key_path(repo_root=repo),
        cl.resolve_report_signing_hmac_key_path(repo_root=repo),
        cl.resolve_command_ledger_path(repo),
        cts.resolve_commit_train_paths(repo)[0].parent,
        ol.resolve_queue_hmac_key_path(repo_root=repo),
        gpo._resolve_push_ledger_path("abc123456789", repo_root=repo),
    ]
    prod_resolved = [
        sgs.resolve_session_grant_hmac_key_path(repo_root=non_temp_repo),
        cl.resolve_report_signing_hmac_key_path(repo_root=non_temp_repo),
        cl.resolve_command_ledger_path(non_temp_repo),
        cts.resolve_commit_train_paths(non_temp_repo)[0].parent,
        ol.resolve_queue_hmac_key_path(repo_root=non_temp_repo),
        gpo._resolve_push_ledger_path("abc123456789", repo_root=non_temp_repo),
    ]
    exp_resolved = [
        ov_map["NK_SESSION_GRANT_HMAC_KEY_PATH"].resolve(),
        ov_map["NK_REPORT_SIGNING_HMAC_KEY_PATH"].resolve(),
        ov_map["NK_COMMAND_LEDGER_PATH"].resolve(),
        ov_map["NK_COMMIT_TRAIN_DIR"].resolve(),
        ov_map["NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH"].resolve(),
        ov_map["NK_GIT_PUSH_LEDGER_PATH"].resolve(),
    ]
    assert temp_resolved == exp_resolved
    assert all(act != exp for act, exp in zip(prod_resolved, exp_resolved))

    prod_env = mcp_tb._build_clean_subprocess_env(repo / "scripts", non_temp_repo)
    temp_env = mcp_tb._build_clean_subprocess_env(repo / "scripts", repo)
    assert "NK_SESSION_GRANT_HMAC_KEY_PATH" not in prod_env and "NK_TEST_EX06_ROOT" not in prod_env
    assert "NK_SESSION_GRANT_HMAC_KEY_PATH" in temp_env and "NK_TEST_EX06_ROOT" in temp_env
    assert "NK_COMMAND_LEDGER_PATH" not in mcp_he.build_clean_env(non_temp_repo)
    assert "NK_COMMAND_LEDGER_PATH" in mcp_he.build_clean_env(repo)

    monkeypatch.setenv("NK_SESSION_GRANT_HMAC_KEY_PATH", str(non_temp_repo / "evil.key"))
    with pytest.raises(OSError, match="tempdir"):
        sgs.resolve_session_grant_hmac_key_path(repo_root=repo)


def test_ws1_posix_ex06_rejects_tmp_and_qbm_has_no_prev_dur_spoofing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[WS-1] POSIX EX-06 rifiuta /tmp, QBM benchmark_runner non copia prev_dur e CI YAML non contiene prev_dur."""
    assert not hasattr(br, "_read_existing_pytest_duration")
    assert not hasattr(br, "_resolve_effective_base_duration")

    ws = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_nodur")
    (ws / "tests" / "test_one.py").write_text("def test_one(): assert True\n", encoding="utf-8")
    (ws / "nk_tracking" / "quality_baseline.json").write_text(json.dumps({"metrics": {"pytest_duration_s": {"value": 1.23}}}), encoding="utf-8")
    fake_dast = tmp_path / "dast_rep.json"
    monkeypatch.setattr(br, "_read_verified_signed_report", lambda *_a, **_k: {"passed": True, "pytest": {"executed": True, "passed": True, "tests_passed": 5, "duration_s": 42.5, "true_branch_coverage_pct": 90.0}})
    reused = br._try_reuse_dast_single_pass(ws, None, None, False, True, False, fake_dast, None, 6, 0)
    assert (reused is not None, "pytest_duration_s" not in reused, reused["pytest_coverage_duration_s"], reused["base_duration_source"]) == (True, True, 42.5, "coverage_pass")

    monkeypatch.setattr(nsg.sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", "/tmp/bad_ex06")
    with pytest.raises(OSError, match="/tmp"):
        nsg.resolve_local_appdata_dir()

    monkeypatch.setenv("XDG_DATA_HOME", "/var/lib/nk_ex06_home")
    assert nsg._resolve_posix_data_base().as_posix().endswith("/var/lib/nk_ex06_home")

    mcp_mod = importlib.import_module("nk_sovereign_mcp")
    monkeypatch.setenv("XDG_DATA_HOME", "/var/tmp/bad_ex06")
    with pytest.raises(OSError, match="/tmp"):
        nsg.resolve_local_appdata_dir()
    with pytest.raises(RuntimeError, match="/tmp"):
        mcp_mod._resolve_posix_ex06_base_stdlib()

    from types import SimpleNamespace
    from _internal.win32_2pc_engine import constants as w2_consts, mutex as w2_mutex

    m_name = "Global\\NK_RepoBatchLock_DeadBeef01234567"
    exp_lock = Path(nsg.prepare_posix_lock_path(m_name))
    assert exp_lock.name == f"{hashlib.sha256(m_name.lower().encode('utf-8')).hexdigest()[:16]}.lock"
    assert w2_mutex.prepare_posix_lock_path is nsg.prepare_posix_lock_path
    fake_fcntl = SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=lambda *_a: None)
    monkeypatch.setattr(w2_consts, "_fcntl", fake_fcntl)
    monkeypatch.setattr(nsg, "_fcntl", fake_fcntl)
    wm = w2_mutex.Win32NamedMutex(m_name, is_path=False)
    wm._acquire_posix()
    try:
        assert exp_lock.exists()
        assert Path(nsg.prepare_posix_lock_path(wm.name)) == exp_lock
    finally:
        wm._release_posix()


def test_ws1_release_packager_excludes_ex06_secrets_and_is_deterministic(tmp_path: Path) -> None:
    """[WS-1] build_release_zip produce archivio deterministico con manifest-only validato e zero segreti EX-06."""
    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_pkg")
    (repo / "nk_docs_and_setup").mkdir(parents=True, exist_ok=True)
    (repo / "nk_docs_and_setup" / "install.ps1").write_text("# ps1\n", encoding="utf-8")
    (repo / "nk_docs_and_setup" / "install.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (repo / "nk_docs_and_setup" / "root_bridge_AGENTS.md").write_text("# Root Bridge\n", encoding="utf-8")
    (repo / "scripts" / "ok.py").write_text("OK = 1\n", encoding="utf-8")
    (repo / ".env").write_text("SECRET=123\n", encoding="utf-8")
    (repo / ".env.local").write_text("LOCAL=1\n", encoding="utf-8")
    (repo / "nk_docs_and_setup" / "nk_hub_oneclick_package.zip").write_bytes(b"zip")
    (repo / "nk_tracking" / "governance_lock_abcd12345678.hmac.json").write_text("{}", encoding="utf-8")
    (repo / "nk_tracking" / "anchor").mkdir(parents=True, exist_ok=True)
    (repo / "nk_tracking" / "anchor" / "session_anchor.jsonl").write_text('{"x":1}\n', encoding="utf-8")
    (repo / "nk_tracking" / "sessions" / "c1").mkdir(parents=True, exist_ok=True)
    (repo / "nk_tracking" / "sessions" / "c1" / "secret.json").write_text("{}", encoding="utf-8")
    (repo / "nk_tracking" / "handoff").mkdir(parents=True, exist_ok=True)
    (repo / "nk_tracking" / "handoff" / "handoff_capsule.json").write_text('{"schema_version":"2.0.0"}\n', encoding="utf-8")
    (repo / "nk_tracking" / "handoff" / "next_session_prompt.md").write_text("ephemeral\n", encoding="utf-8")

    lock_p = repo / "nk_tracking" / "governance_lock.json"
    fmap = ol.scan_directory_lf_hashes(repo / "scripts")
    wr = ol.write_oracle_lock_manifest(lock_p, repo / "scripts", fmap, sign_hmac=False)
    assert wr["passed"] is True

    out_a = tmp_path / "out" / "pkg_a.zip"
    out_b = tmp_path / "out" / "pkg_b.zip"
    res_a = build_release_zip(repo, out_a)
    res_b = build_release_zip(repo, out_b)
    assert res_a["passed"] is True
    assert res_a["sha256"] == res_b["sha256"]

    with zipfile.ZipFile(out_a, "r") as zf:
        names = set(zf.namelist())
    assert ".agents/AGENTS.md" in names
    assert ".agents/plugins.json" in names
    assert "NK Proget/Locale/.gitkeep" in names
    assert "NK_Hub/nk_tracking/governance_lock.json" in names
    forbidden_entries = {
        "NK_Hub/.env",
        "NK_Hub/.env.local",
        "NK_Hub/nk_docs_and_setup/nk_hub_oneclick_package.zip",
        "NK_Hub/nk_tracking/handoff/next_session_prompt.md",
    }
    assert forbidden_entries.isdisjoint(names)
    assert "NK_Hub/nk_tracking/handoff/handoff_capsule.json" in names
    for name in names:
        assert not name.endswith(".hmac.json") and not name.endswith(".key")
        assert "session_anchor.jsonl" not in name and "/sessions/" not in name


def test_w55_tcb_closure_gov_lock_fail_closed_and_strict_json(tmp_path: Path) -> None:
    """[Wave-R5.5] Chiusura TCB subpackage TIER_C, fail-closed gov_lock su HUB e JSON strict."""
    import nk_hook_gate as hg
    from _internal.nk_hook_gate import json_io as jio
    from _internal.win32_2pc_engine.hooks_canary_validator import _item_has_valid_ro_pretooluse
    from _internal.win32_2pc_engine.tier_classifier import classify_staging_tier

    tcb_subs = [
        "scripts/_internal/builder_mutation_gate/__init__.py",
        "scripts/_internal/nk_session_handoff/registry_core.py",
        "scripts/_internal/nk_session_bootstrap/bootstrap.py",
        "scripts/_internal/vibe_sprint_router/router_core.py",
        "scripts/_internal/quality_baseline_manager/ratchet_core.py",
        "scripts/_internal/nk_night_queue/__init__.py",
        "scripts/_internal/nk_janitor/__init__.py",
    ]
    cls_res = classify_staging_tier(_HUB_ROOT, tcb_subs)
    assert cls_res["effective_tier"] == "TIER_C" and len(cls_res["tier_c_paths"]) == len(tcb_subs) and not cls_res["tier_b_paths"]

    hub_no_lock = FakeWorkspaceBuilder.make_hub(tmp_path / "hub_missing_lock")
    (hub_no_lock / "scripts" / "nk_sovereign_mcp.py").write_text("# mcp\n", encoding="utf-8")
    (hub_no_lock / ".agents" / "plugins" / "nk-gate").mkdir(parents=True, exist_ok=True)
    (hub_no_lock / ".agents" / "plugins" / "nk-gate" / "hooks.json").write_text("{}", encoding="utf-8")
    assert hg_cd._verify_session_governance_lock(hub_no_lock) == (False, "governance_lock_missing")

    for bad_js in ('{"a": 1, "a": 2}', '{"x": NaN}', '{"x": Infinity}'):
        with pytest.raises(ValueError):
            jio._loads_strict_hook_json(bad_js)
        assert hg_cd._parse_stdin_text_payload(bad_js)[1] is True

    assert _item_has_valid_ro_pretooluse({"matcher": "fake_read_file|grep_search_x", "command": "python scripts/nk_hook_gate.py"}) is False
    (hub_no_lock / ".staging" / "lanes" / "l_stop").mkdir(parents=True, exist_ok=True)
    (hub_no_lock / "STOP_QUEUE").write_text("halt\n", encoding="utf-8")
    assert hg._inline_has_stop_queue_or_night(str(hub_no_lock), "cid_stop_chk") is True

    import nk_sovereign_mcp as smcp
    assert set(smcp._EXTRA_TCB_REPO_FILES) == set(gs.GOV_LOCK_EXTRA_REPO_FILES)
