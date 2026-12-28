# [ROLE]: Domain-named regression tests for v10.2 security, dual-HMAC, hook, paths, and GC fixes.
"""Test di regressione v10.2 su fail-closed reparse, dual-HMAC snapshot, hook EX-06/D4 e GC."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.fast

_SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import _boot
import nk_hook_gate as nhg
from _internal.nk_common import io as nk_io
from _internal.nk_common import nvme_fs_ops, paths
from _internal.nk_hook_gate import cli_fastpath_helpers as cfh
from _internal.nk_hook_gate import env_gemini_paths as egp
from _internal.nk_hook_gate import inline_fast_ro as ifr
from _internal.nk_hook_gate import path_primitives as pp
from _internal.nk_hook_gate import path_safety as ps
from _internal.nk_janitor import chat_and_artifacts as ca
from _internal.nk_janitor import quarantine_and_gc as qgc
from _internal.nk_session_bootstrap import temp_gc_ops as tgo
from _internal.platform_runner import evidence_cache as ec
from _internal.rsi_convergence_engine import canary_holdout as ch
from _internal.tensor_rsi import materializer as mat
from _internal.win32_2pc_engine import journal as jrn
from _internal.win32_2pc_engine import rollback_snapshots as rsn
from _internal.ast_guard_validator import opengrep_runner as ogr
from _internal.dast_sandbox_runner import project_profile as proj_prof

_REQUIRED_EX06_KEYS = frozenset(
    {
        "NK_JOURNAL_V3_HMAC_KEY_PATH",
        "NK_ROLLBACK_SNAPSHOTS_DIR",
        "NK_TENSOR_RSI_HMAC_KEY_PATH",
        "NK_HOLDOUT_HMAC_KEY_PATH",
        "NK_CANARY_HMAC_SECRET",
        "NK_GOVERNANCE_HMAC_KEY_PATH",
    }
)


def test_reparse_entry_fail_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = tmp_path / "does_not_exist.txt"
    assert nk_io.is_reparse_entry(missing) is False

    def _raise_not_dir(_path: Any) -> Any:
        raise NotADirectoryError("not a dir")

    monkeypatch.setattr(os, "lstat", _raise_not_dir)
    assert nk_io.is_reparse_entry(missing) is False

    def _raise_perm(_path: Any) -> Any:
        raise PermissionError("access denied")

    monkeypatch.setattr(os, "lstat", _raise_perm)
    assert nk_io.is_reparse_entry(missing) is True

    def _raise_value(_path: Any) -> Any:
        raise ValueError("bad path")

    monkeypatch.setattr(os, "lstat", _raise_value)
    assert nk_io.is_reparse_entry(missing) is True


def test_handle_rm_readonly_logs_locked_path(caplog: pytest.LogCaptureFixture) -> None:
    def _always_fail(_path: str) -> None:
        raise PermissionError("locked file")

    with caplog.at_level(logging.DEBUG, logger=nvme_fs_ops.__name__):
        nvme_fs_ops._handle_rm_readonly(_always_fail, r"C:\nonexistent\locked.bin", None)
    assert any("locked.bin" in rec.message for rec in caplog.records)


def test_journal_hmac_env_guard_and_dual_exclude(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside_key = Path(r"C:\Antigravity\outside_journal_hmac.key")
    monkeypatch.setenv("NK_JOURNAL_V3_HMAC_KEY_PATH", str(outside_key))
    with pytest.raises(OSError, match="tempdir"):
        jrn.resolve_journal_hmac_key_path()

    temp_key = tmp_path / "keys" / "journal_v3_hmac.key"
    monkeypatch.setenv("NK_JOURNAL_V3_HMAC_KEY_PATH", str(temp_key))
    assert jrn.resolve_journal_hmac_key_path() == temp_key.resolve()

    manifest = {"batch_id": "b1", "entries": []}
    signed = jrn._sign_manifest(dict(manifest))
    with_snap_hmac = {**signed, "snapshot_hmac": "a" * 64}
    jrn._verify_manifest_hmac(with_snap_hmac)


def test_dual_hmac_snapshot_nesting_and_safe_rmtree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    pre_dir = tmp_path / "pre"
    pre_dir.mkdir()
    snap_base = tmp_path / "snaps"
    key_path = tmp_path / "gov_hmac.key"
    key_bytes = b"k" * 32
    key_path.write_bytes(key_bytes)
    monkeypatch.setenv("NK_ROLLBACK_SNAPSHOTS_DIR", str(snap_base))

    pre_file = pre_dir / "item.bin"
    raw = b"hello-snapshot"
    pre_file.write_bytes(raw)
    import zlib

    entry = {
        "existed_before": True,
        "target_path": str(repo / "item.bin"),
        "relative_path": "item.bin",
        "preimage_file": str(pre_file),
        "preimage_sha256": hashlib.sha256(raw).hexdigest(),
        "preimage_crc32": zlib.crc32(raw) & 0xFFFFFFFF,
    }
    orig_manifest = {
        "batch_id": "batch_new",
        "entries": [entry],
        "hmac_sha256": "b" * 64,
    }

    safe_calls: list[Path] = []
    orig_safe_rmtree = rsn.safe_rmtree

    def _spy_safe_rmtree(target: Path) -> bool:
        safe_calls.append(target)
        return orig_safe_rmtree(target)

    monkeypatch.setattr(rsn, "safe_rmtree", _spy_safe_rmtree)

    old_snap = rsn.save_durable_rollback_snapshot(
        repo,
        "batch_old",
        {"batch_id": "batch_old", "entries": []},
        pre_dir,
        retention=1,
        key_path=key_path,
    )
    time.sleep(0.02)
    new_snap = rsn.save_durable_rollback_snapshot(
        repo, "batch_new", orig_manifest, pre_dir, retention=1, key_path=key_path
    )
    assert safe_calls
    assert not old_snap.exists()

    saved = json.loads((new_snap / "manifest.json").read_text(encoding="utf-8"))
    assert "hmac_sha256" not in saved
    assert saved["journal_manifest"] == orig_manifest
    assert rsn._compute_snapshot_hmac(saved, key_bytes) == rsn._compute_snapshot_hmac(
        {**saved, "hmac_sha256": "c" * 64}, key_bytes
    )


def test_protojson_args_and_empty_shadow() -> None:
    pay = {"tool_call": {"name": "read_file", "args": {"Path": "README.md"}}}
    assert ifr._inline_extract_args_dict(pay) == {"Path": "README.md"}

    pay_str_args = {"tool_call": {"name": "swarm", "args": '{"action": "model"}'}}
    assert ifr._inline_post_parse_args(pay_str_args) == (True, {"action": "model"})

    pay_empty_shadow = {
        "tool_input": "   ",
        "tool_call": {"name": "swarm", "args": {"action": "title"}},
    }
    assert ifr._inline_post_parse_args(pay_empty_shadow) == (True, {"action": "title"})

    pay_empty_str_shadow = {
        "tool_input": "",
        "arguments": '{"action": "add"}',
    }
    assert ifr._inline_post_parse_args(pay_empty_str_shadow) == (True, {"action": "add"})


def test_ex06_three_list_parity() -> None:
    assert _REQUIRED_EX06_KEYS.issubset(set(ifr._FAST_EX06_ENV))
    assert _REQUIRED_EX06_KEYS.issubset(set(pp._EX06_ENV_KEYS))
    assert _REQUIRED_EX06_KEYS.issubset(set(cfh._EX06_ENV_KEYS))


def test_d4_brain_scratch_allow_vs_config_deny() -> None:
    env_pfx = ("c:/users/demo",)
    assert (
        ifr._inline_hits_d4(
            "C:/Users/demo/.gemini/antigravity/brain/cid1/task.md", env_prefixes=env_pfx
        )
        is False
    )
    assert (
        ifr._inline_hits_d4(
            "C:/Users/demo/.gemini/antigravity/scratch/work/note.md", env_prefixes=env_pfx
        )
        is False
    )
    assert (
        ifr._inline_hits_d4("C:/Users/demo/.gemini/config/plugins/foo.json", env_prefixes=env_pfx)
        is True
    )
    assert (
        ifr._inline_hits_d4(
            "C:/Users/demo/.gemini/antigravity/brain/cid1/.env", env_prefixes=env_pfx
        )
        is True
    )
    assert (
        ifr._inline_hits_d4(
            "C:/Users/demo/.gemini/antigravity/brain/cid1/../config/secret.json",
            env_prefixes=env_pfx,
        )
        is True
    )
    assert ifr._inline_hits_d4("gemini-flash notes", env_prefixes=env_pfx) is False
    assert (
        cfh._low_path_hits_sensitive(
            "c:/users/demo/.gemini/antigravity/brain/cid1/note.md", env_pfx
        )
        is False
    )
    assert (
        cfh._low_path_hits_sensitive("c:/users/demo/.gemini/config/plugins/foo.json", env_pfx)
        is True
    )


def test_post_orch_tool_coverage() -> None:
    for act in ("kill", "add", "status", "model", "title"):
        assert ifr._inline_post_is_orch_tool("swarm", {"action": act}) is True
    assert ifr._inline_post_is_orch_tool("swarm", {"action": "read"}) is False
    assert ifr._inline_post_is_orch_tool("invoke_subagent", {}) is True
    assert ifr._inline_post_is_orch_tool("invoke_subagent", {"TypeName": "research"}) is True
    assert ifr._inline_post_is_orch_tool("run_workflow", {}) is True
    assert ifr._inline_post_is_orch_tool("read_file", {}) is False


def test_strip_verified_hub_repo_rel_nk_core_fallback(tmp_path: Path) -> None:
    ws_core = tmp_path / "ws_core"
    (ws_core / "platform" / "NK Core" / "scripts").mkdir(parents=True)
    assert ifr._strip_verified_hub_repo_rel("nk_hub/README.md", str(ws_core)) == "README.md"

    ws_legacy = tmp_path / "ws_legacy"
    (ws_legacy / "NK_Hub" / "scripts").mkdir(parents=True)
    assert ifr._strip_verified_hub_repo_rel("nk_hub/README.md", str(ws_legacy)) == "README.md"


def test_boot_and_hook_gate_pyz_support(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_pyz = str(tmp_path / "bundle.pyz" / "scripts")
    monkeypatch.setattr(_boot, "resolve_prod_scripts_dir", lambda _f: (fake_pyz, fake_pyz, False))
    monkeypatch.setattr(
        _boot.os.path,
        "isdir",
        lambda p: False if ".pyz" in str(p).lower() else os.path.exists(p),
    )
    monkeypatch.setattr(_boot.sys, "path", list(sys.path))
    source_boot = (Path(_boot.__file__)).read_text(encoding="utf-8")
    source_nhg = (Path(nhg.__file__)).read_text(encoding="utf-8")
    assert '".pyz" in cand_dir.lower()' in source_boot
    assert '".pyz" in _cand_dir.lower()' in source_nhg


def test_canary_holdout_win32_appdata_and_env_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    la_win = tmp_path / "win_la"
    la_win.mkdir()
    assert (
        ch._fallback_holdout_dir(platform_name="win32", appdata_fn=lambda: la_win)
        == (la_win / "nk_holdout").resolve()
    )

    monkeypatch.delenv("NK_CANARY_HMAC_SECRET", raising=False)
    monkeypatch.setenv("NK_HOLDOUT_HMAC_KEY_PATH", r"C:\Antigravity\outside_holdout.key")
    with pytest.raises(OSError, match="tempdir"):
        ch._resolve_offrepo_hmac_key(create_if_missing=False)

    monkeypatch.setenv("NK_CANARY_HMAC_SECRET", "raw-secret-bytes-keep")
    assert ch._resolve_offrepo_hmac_key(create_if_missing=False) == b"raw-secret-bytes-keep"


def test_gc_protects_backups_and_rollback_retention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    la = tmp_path / "nk_hub"
    old_ts = time.time() - (30 * 86400.0)

    rb = la / "rollback_snapshots" / "old_snap"
    rb.mkdir(parents=True)
    rb_man = rb / "manifest.json"
    rb_man.write_text("{}", encoding="utf-8")
    os.utime(rb_man, (old_ts, old_ts))
    os.utime(rb, (old_ts, old_ts))

    keys_dir = la / "evidence_cache" / "signing_keys"
    keys_dir.mkdir(parents=True)
    keys_data = keys_dir / "data.bin"
    keys_data.write_bytes(b"secret")
    os.utime(keys_data, (old_ts, old_ts))
    os.utime(keys_dir, (old_ts, old_ts))

    stale_cache = la / "evidence_cache" / "stale_entry"
    stale_cache.mkdir(parents=True)
    stale_item = stale_cache / "item.json"
    stale_item.write_text("{}", encoding="utf-8")
    os.utime(stale_item, (old_ts, old_ts))
    os.utime(stale_cache, (old_ts, old_ts))

    pinned_ledger = la / "ledgers" / "f7af67aadef8"
    pinned_ledger.mkdir(parents=True)
    pinned_file = pinned_ledger / "ledger.jsonl"
    pinned_file.write_text("{}\n", encoding="utf-8")
    os.utime(pinned_file, (old_ts, old_ts))
    os.utime(pinned_ledger, (old_ts, old_ts))

    orphan_ledger = la / "ledgers" / "000000000000"
    orphan_ledger.mkdir(parents=True)
    orphan_file = orphan_ledger / "ledger.jsonl"
    orphan_file.write_text("{}\n", encoding="utf-8")
    os.utime(orphan_file, (old_ts, old_ts))
    os.utime(orphan_ledger, (old_ts, old_ts))

    monkeypatch.setattr(qgc, "resolve_local_appdata_dir", lambda: tmp_path)
    res = qgc.gc_localappdata_nk_hub(
        dry_run=False, max_age_hours=24.0, orphan_state_max_age_days=7.0
    )
    assert rb.exists()
    assert keys_dir.exists()
    assert not stale_cache.exists()
    assert pinned_ledger.exists()
    assert not orphan_ledger.exists()
    assert "evidence_cache/stale_entry" in res["cache_files_removed"]
    assert "ledgers/000000000000" in res["orphan_state_dirs_removed"]


def test_temp_gc_ops_protects_preswap_and_cabina_backups_and_flat_policy(
    tmp_path: Path,
) -> None:
    tmp_root = tmp_path / "tmp"
    tmp_root.mkdir()
    old_ts = time.time() - 7200.0
    for dname in (
        "nk_canary_preswap",
        "nk_cabina_backup_pre_v4_20261228",
        "nk_cabina_pre_passo2_backup_abc",
        "nk_custom_orphan_123",
    ):
        d = tmp_root / dname
        d.mkdir()
        os.utime(d, (old_ts, old_ts))
    flat_f = tmp_root / "nk_flat_sample_99.tmp"
    flat_f.write_text("stale", encoding="utf-8")
    os.utime(flat_f, (old_ts, old_ts))

    policy_f = tmp_path / "gc_policy.json"
    policy_f.write_text(
        json.dumps(
            {
                "extra_orphan_prefixes": ["nk_custom_orphan_"],
                "extra_flat_file_patterns": ["nk_flat_sample_*.tmp"],
            }
        ),
        encoding="utf-8",
    )
    jrn_c, sb_c, orphans = tgo._scan_tmp_root_once(
        tmp_root, time.time() - 60.0, None, policy_path=policy_f
    )
    assert not jrn_c and not sb_c
    found_names = {item[1] for bucket in orphans.values() for item in bucket}
    assert "nk_canary_preswap" not in found_names
    assert "nk_cabina_backup_pre_v4_20261228" not in found_names
    assert "nk_cabina_pre_passo2_backup_abc" not in found_names
    assert "nk_custom_orphan_123" in found_names
    assert "nk_flat_sample_99.tmp" in found_names


def test_paths_nk_progetti_and_tombstone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NK_PROGET_ROOT", raising=False)
    assert paths.is_nk_proget_online_path(r"C:\Antigravity\NK Proget\Online\App") is True
    assert paths.is_nk_proget_locale_path(r"C:\Antigravity\NK Proget\Locale\App") is True
    assert paths.is_nk_proget_locale_path(r"C:\Antigravity\projects\NK Progetti\App") is True
    assert paths.is_nk_proget_locale_path(r"C:\Antigravity\NK Proget\Online\App") is False
    assert (
        paths.is_external_projects_staging_path(
            r"C:\Antigravity\projects\NK Progetti\App\.staging\file.py"
        )
        is True
    )
    assert (
        paths.cmd_mentions_nk_proget_locale(r"cd 'C:\Antigravity\projects\NK Progetti\App'") is True
    )
    assert (
        paths.cmd_mentions_external_project(r"dir C:\Antigravity\projects\NK Progetti\App") is True
    )

    proj_root = tmp_path / "projects" / "NK Progetti"
    proj_root.mkdir(parents=True)
    loc_r, onl_r = paths.resolve_nk_proget_roots(tmp_path)
    assert loc_r == proj_root.resolve()
    assert onl_r is None


def test_localappdata_sites_route_via_resolver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_la = tmp_path / "resolved_la"
    fake_la.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "spoofed_la"))

    import _internal.nk_common.nvme_storage_guards as nsg

    monkeypatch.setattr(nsg, "resolve_local_appdata_dir", lambda **_kw: fake_la)
    monkeypatch.setattr(ca, "resolve_local_appdata_dir", lambda **_kw: fake_la)
    monkeypatch.setattr(ogr, "resolve_local_appdata_dir", lambda **_kw: fake_la)
    monkeypatch.setattr(ec, "resolve_local_appdata_dir", lambda **_kw: fake_la)
    monkeypatch.setattr(mat, "resolve_local_appdata_dir", lambda **_kw: fake_la)

    ok_app, app_dir = nhg._inline_appdata_hook_dir()
    assert ok_app is True and app_dir.startswith(str(fake_la))
    assert any(str(fake_la) in str(r) for r in pp._iter_protected_local_appdata_roots())
    assert str(ca._resolve_archived_cache_path(None, tmp_path)).startswith(str(fake_la))
    assert egp._lookup_home_or_la("LOCALAPPDATA") == str(fake_la)
    assert str(mat.resolve_candidate_dir("sess1", "cand1")).startswith(str(fake_la))
    assert ps._is_temp_root_path(fake_la / "Temp" / "x.txt") is True
    with pytest.raises(ValueError, match="vault"):
        proj_prof._assert_not_vault_and_no_reparse(fake_la / "nk_hub" / "fe")
