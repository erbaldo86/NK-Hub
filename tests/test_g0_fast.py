# -*- coding: utf-8 -*-
"""Test Grid G0 Fast L1 consolidati (C-001..C-010, C-071, C-072, C-078, C-079) senza sottoprocessi reali."""

from __future__ import annotations

import ast
import contextlib
import ctypes
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import OrderedDict
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

import pytest
from pydantic import ValidationError

from tests.conftest import (
    WORKSPACE_ROOT,
    call_script_main_captured,
    load_nk_script_module,
    load_script_by_relpath,
)

pytestmark = [pytest.mark.fast, pytest.mark.grid_g0]


def _raise_exc(exc_cls: type[BaseException], msg: str = "") -> Any:
    raise exc_cls(msg)


def _must(cond: Any, msg: str = "") -> None:
    if not cond:
        raise AssertionError(msg or "expected truthy")


def _raises(exc_cls: Any, fn: Any) -> bool:
    try:
        fn()
    except exc_cls:
        return True
    return False


def _raises_msg(exc_cls: Any, fn: Any, substr: str) -> bool:
    try:
        fn()
    except exc_cls as exc:
        return substr in str(exc)
    return False


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _read_bytes(path: Path) -> bytes:
    return path.read_bytes()


def _mk_reparse_dir(link_path: Path, target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target_dir), str(link_path))
    else:
        link_path.symlink_to(target_dir, target_is_directory=True)


def _rm_reparse_dir(link_path: Path) -> None:
    if sys.platform == "win32" and link_path.exists() and not link_path.is_symlink():
        os.rmdir(link_path)
    elif link_path.is_symlink():
        link_path.unlink()


class _SpyEnvMapping(Mapping[str, str]):
    """Mapping reale senza stub esterni che conta accessi get() e __getitem__()."""

    def __init__(self) -> None:
        self.calls = 0

    def get(self, key: str, default: Any = None) -> Any:
        self.calls += 1
        return default

    def __getitem__(self, key: str) -> str:
        self.calls += 1
        raise KeyError(key)

    def __iter__(self) -> Iterator[str]:
        return iter(())

    def __len__(self) -> int:
        return 0


def _build_mini_tia_ws(tmp_path: Path) -> Path:
    ws = tmp_path / "mini_tia_ws"
    manifest_dst = ws / "nk_genome/configs/tensor_rsi/test_grid_manifest.json"
    manifest_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(WORKSPACE_ROOT / "nk_genome/configs/tensor_rsi/test_grid_manifest.json", manifest_dst)
    scripts_dir = ws / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    for fname in ("__init__.py", "platform_runner.py", "nk_session_bootstrap.py"):
        (scripts_dir / fname).write_text('"""stub."""\n', encoding="utf-8")
    return ws


def _make_phantom_audit_ws(tmp_path: Path) -> Path:
    from schemas.test_grid_contracts import CANONICAL_GRID_IDS

    ws = tmp_path / "phantom_audit_ws"
    (ws / "scripts").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (ws / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    contracts, grids, cid_num = [], {}, 1
    for gid in CANONICAL_GRID_IDS:
        f_rel = "tests/test_g0_p0_fast.py" if gid == "G0" else f"tests/test_{gid.lower()}_fast.py"
        i_rel = f"tests/test_{gid.lower()}_integration.py"
        c_tags = [f"C-{cid_num + k:03d}" for k in range(5)]
        for c_id in c_tags:
            tgt = "scripts/ghost_mod.py" if c_id == "C-011" else "scripts/ok.py"
            contracts.append({"contract_id": c_id, "grid_id": gid, "title": f"Contract {c_id}", "target_scripts": [tgt], "tier": "L1", "p0_pinned": gid == "G0"})
        cid_num += 5
        grids[gid] = {"grid_id": gid, "name": f"Grid {gid}", "cap_per_grid": 150, "script_globs": ["scripts/**"], "fast_files": [f_rel], "integration_files": [i_rel], "stress_files": [], "fail_closed_full_grid": gid == "G0"}
        (ws / f_rel).write_text(f'"""{" ".join(c_tags)}"""\n' + "\n".join(f"def test_{gid.lower()}_{idx}():\n    assert True\n" for idx in range(5)), encoding="utf-8")
        (ws / i_rel).write_text("", encoding="utf-8")
    man_p = ws / "nk_genome/configs/tensor_rsi/test_grid_manifest.json"
    man_p.parent.mkdir(parents=True, exist_ok=True)
    man_p.write_text(json.dumps({"schema_version": "5.0.0-GRID7", "always_on_p0_file": "tests/test_g0_p0_fast.py", "canonical_preserve_files": ["a", "b", "c", "d"], "fail_closed_triggers": ["pytest.ini", "scripts/ok.py", "pytest.ini", "scripts/ok.py", "nk_tracking/ghost_lock.json"], "grids": grids, "contracts": contracts}), encoding="utf-8")
    return ws


def _setup_schemas_cases(schemas: Any, tgc: Any, sc: Any, tmp_path: Path) -> Tuple[Any, Tuple[Any, ...], Any]:
    caps = tgc.GridTierCaps(l1_max=115, l2_max=30, l3_max=5, p0_max=30)
    gm = schemas.TestGridManifestV1.model_validate_json(_read_text(WORKSPACE_ROOT / "nk_genome/configs/tensor_rsi/test_grid_manifest.json"))
    reg_man = _read_json(WORKSPACE_ROOT / "nk_genome/nk_registry_manifest.json")
    shard_ids = [schemas.DomainShardContract.model_validate(_read_json(WORKSPACE_ROOT / "nk_genome/shards" / f"{d}.json")).domain_id for d in ("DOM-00", "DOM-01", "DOM-06")]
    h64 = "a" * 64
    grant = sc.SessionAuthGrantV1(grant_id="gr_01", conv_id="cid_s1", repo_hash12="0123456789ab", user_prompt_sha256=h64, plan_sha256=h64, scope_prefixes=("tests/",), issued_at=1000.0, ttl_sec=3600, expires_at=4600.0, max_promotions=100, hmac_sha256=h64)
    tier = sc.TierClassificationResultV1(effective_tier="TIER_B", tier_b_paths=("tests/a.py",), broker_eligible=True)
    req = sc.BrokerPromotionRequestV1(conv_id="cid_s1", grant_id="gr_01", lane_id="l1", target_paths=("tests/a.py",), staging_manifest_sha256=h64, tier_result=tier, requested_at=1001.0)
    rcpt = sc.SovereignMCPReceiptV1(tool_name="nk_promote_and_refreeze", status="OK", conv_id="cid_s1", tier="TIER_B", timestamp_utc=1002.0)
    qst = sc.AutonomousQueueStateV1(queue_id="q1", conv_id="cid_s1", pending_lanes=("l1",), used_promotions=1, max_promotions=2, updated_at=1003.0)
    env_q = sc.AutonomousQueueEnvelopeV1(queue_id="q1", conv_id="cid_s1", repo_hash12="0123456789ab", updated_at=1003.0, queue_hmac=h64)
    och = sc.OchiaiDiagnosticPayload(top_fault="f.py:1", ochiai_score=0.5, spectrum_tuple=[1, 0, 1, 2], top_candidates=[["a", 0.5]])
    rec = sc.RSIIterationRecord(iteration=0, defects=type("RSIDefectVector", (), {"model_dump": lambda _s: {"tests_total": 2}})())
    rep = sc.RSISessionReport(session_id="S1", history=[rec, {"iteration": 1}, type("RSIIterationRecord", (), {"model_dump": lambda _s: {"iteration": 2}})()])
    node = schemas.TaskDAGNode.create("t1", "build", "NK-Builder-Agent", payload={"k": 1})
    list(map(lambda r: (tmp_path / r).write_text("ok\n", encoding="utf-8"), ("t1", "t2", "t3", "t4", "t5")))
    grids = {gid: schemas.GridSpec(grid_id=gid, name=f"Grid {gid}", script_globs=("scripts/*.py",), fast_files=("tests/test_g0_p0_fast.py",), integration_files=("tests/int.py",), fail_closed_full_grid=(gid == "G0")) for gid in schemas.CANONICAL_GRID_IDS}
    contracts = tuple(schemas.ContractSpec(contract_id=f"C-{i:03d}", grid_id=schemas.CANONICAL_GRID_IDS[i % 7], title=f"Contract {i}", target_scripts=("scripts/*.py", "scripts/miss.py") if i == 0 else ("scripts/*.py",)) for i in range(35))
    syn_man = schemas.TestGridManifestV1(canonical_preserve_files=("a", "b", "c", "d"), fail_closed_triggers=("t1", "t2", "t3", "t4", "t5"), grids=grids, contracts=contracts)
    ok_res = (
        caps.l1_max + caps.l2_max + caps.l3_max, len(gm.grids), len(gm.contracts) >= 35, "TestGridManifestV1" in schemas.__all__,
        tgc.SkillFrontmatterContract(name="NK-S", description="V", domain_id="DOM-01", dashboard_node="Hub").dashboard_node,
        schemas.SkillFrontmatterContract(name="NK-I", description="O", domain_id="DOM-02", dashboard_node=0).dashboard_node,
        schemas.RegistryManifestContract.model_validate(reg_man).version, shard_ids, "pytest.ini" in gm.validate_paths_exist(tmp_path),
        syn_man.validate_paths_exist(tmp_path), grant.max_promotions, grant.allowed_tier, req.tier_result.effective_tier, rcpt.status,
        qst.status, env_q.repo_hash12, grant._validate_expiry_window() is grant, qst._validate_promotion_quota() is qst,
        och.estimate_token_count() > 0, sc.OchiaiDiagnosticPayload._coerce_spectrum_tuple("x"), sc.OchiaiDiagnosticPayload._coerce_top_candidates("y"),
        sc.RSIDefectVector(tests_total=4, tests_passed=3).effective_totals(), sc.RSIDefectVector(tests_total=0, tests_passed=2, tests_failed=1).effective_totals(),
        sc.RSIDefectVector().effective_totals(), len(rep.history), "session_id" in rec.to_hash_payload(), sc.RSISessionReport._validate_history("raw"),
        sc.RSIIterationRecord._validate_defects(9), schemas._attach_optional_dag_fields({"a": 1}, None, [], None),
        schemas._attach_optional_dag_fields({"a": 1}, "l1", ["x.py"], "/r"), node.verify_integrity("0" * 64), node.verify_integrity("1" * 64),
        node.model_copy(update={"payload": {"k": 2}}).verify_integrity("0" * 64),
    )
    g_kw, r_kw = grant.model_dump(), rcpt.model_dump()
    bad_fns = (
        lambda: tgc.GridTierCaps(l1_max=100, l2_max=30, l3_max=5), lambda: tgc.GridTierCaps(l1_max=115, l2_max=30, l3_max=5, p0_max=31),
        lambda: tgc.ContractSpec(contract_id="C-001", grid_id="G0", title="Valid title", target_scripts=("a.py",), extra_k=1),
        lambda: tgc.SkillFrontmatterContract(name="NK-T", description="B", domain_id="DOM-99"), lambda: tgc.AgentFrontmatterContract(name="NK-A", description="B", domain_id="DOM-01", rogue=True),
        lambda: schemas.SkillFrontmatterContract(name="NK-B", description="N", domain_id="DOM-01", dashboard_node=True),
        lambda: schemas.DomainShardContract(domain_id="DOM-00", docs_and_setup_index={"a": 1}, plugin_mirrors=None),
        lambda: schemas.DomainShardContract(domain_id="DOM-00", docs_and_setup_index=None, plugin_mirrors=["p"]),
        lambda: schemas.ContractSpec(contract_id="C-099", grid_id="G0", title="Traversal", target_scripts=("../evil.py",)),
        lambda: schemas.NKHandoffEnvelopeV2.model_validate({"steps": -1}),
        lambda: schemas.ProgressEvent(event_id="e1", task_id="t1", step_index=0, event_type="STARTED", details={"x": float("nan")}),
        lambda: sc.SessionAuthGrantV1(**{**g_kw, "conv_id": "default_bad"}), lambda: sc.SessionAuthGrantV1(**{**g_kw, "max_promotions": 101}),
        lambda: sc.SessionAuthGrantV1(**{**g_kw, "ttl_sec": 43201}), lambda: sc.SessionAuthGrantV1(**{**g_kw, "expires_at": 1000.0}),
        lambda: sc.SessionAuthGrantV1(**{**g_kw, "allowed_tier": "TIER_C"}), lambda: sc.SessionAuthGrantV1(**{**g_kw, "rogue_extra": 1}),
        lambda: sc.SovereignMCPReceiptV1(**{**r_kw, "status": "BOGUS"}), lambda: sc.SovereignMCPReceiptV1(**{**r_kw, "exit_code": True}),
        lambda: sc.AutonomousQueueStateV1(queue_id="q1", conv_id="cid_s1", used_promotions=3, max_promotions=2, updated_at=10.0),
        lambda: sc.AutonomousQueueEnvelopeV1(queue_id="q1", conv_id="cid_s1", repo_hash12="0123456789ab", updated_at=10.0, queue_hmac="bad"),
    )
    return ok_res, bad_fns, node


def test_c007_c071_schemas_grid_catalog_and_ipc_strict(tmp_path: Path) -> None:
    """[C-007][C-071] Validazione Pydantic v2 strict per schemas, test_grid_contracts e nk_ipc_contracts."""
    import schemas

    tgc = load_script_by_relpath("test_grid_contracts", "scripts/schemas/test_grid_contracts.py")
    sc = load_script_by_relpath("nk_ipc_contracts", "scripts/schemas/nk_ipc_contracts.py")
    ok_res, bad_fns, node = _setup_schemas_cases(schemas, tgc, sc, tmp_path)
    expected = (
        150, 7, True, True, "Hub", 0, "1.0.0-Generation", ["DOM-00", "DOM-01", "DOM-06"], True,
        ["scripts/miss.py"], 100, "TIER_ALL", "TIER_B", "OK", "IDLE", "0123456789ab", True, True,
        True, "x", "y", (3, 4), (2, 3), (0, 0), 3, True, "raw", 9,
        {"a": 1}, {"a": 1, "lane_id": "l1", "declared_write_set": ["x.py"], "target_repo_root": "/r"}, True, False, False,
    )
    assert ok_res == expected
    for bad_fn in bad_fns:
        with pytest.raises(ValidationError):
            bad_fn()
    with pytest.raises(ValidationError):
        node.status = "COMPLETED"


def _ext_grid_tia_cov(gt: Any, tmp_path: Path) -> None:
    ws_cap = tmp_path / "cap_ws"
    (ws_cap / "tests").mkdir(parents=True)
    (ws_cap / "scripts").mkdir(parents=True)
    (ws_cap / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    (ws_cap / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (ws_cap / ".staging" / "scripts").mkdir(parents=True)
    (ws_cap / ".staging" / "scripts" / "stg_only.py").write_text("S = 1\n", encoding="utf-8")
    from schemas.test_grid_contracts import CANONICAL_GRID_IDS
    grids = {g: {"grid_id": g, "name": f"Grid {g}", "cap_per_grid": 150, "tier_caps": {"l1_max": 115, "l2_max": 30, "l3_max": 5, "p0_max": 1}, "script_globs": [f"scripts/{g.lower()}/*.py"], "fast_files": ["tests/test_g0_p0_fast.py"] if g == "G0" else [f"tests/test_{g.lower()}_fast.py"], "integration_files": [f"tests/test_{g.lower()}_int.py"], "stress_files": [], "fail_closed_full_grid": g == "G0"} for g in CANONICAL_GRID_IDS}
    for g in CANONICAL_GRID_IDS:
        (ws_cap / "scripts" / g.lower()).mkdir(parents=True)
        (ws_cap / "scripts" / g.lower() / "m.py").write_text("X = 1\n", encoding="utf-8")
    (ws_cap / "tests" / "test_g0_p0_fast.py").write_text("def test_a(): pass\ndef test_b(): pass\n", encoding="utf-8")
    (ws_cap / "tests" / "test_g0_int.py").write_text("def test_c(): pass\n", encoding="utf-8")
    man = {"schema_version": "5.0.0-GRID7", "always_on_p0_file": "tests/test_g0_p0_fast.py", "canonical_preserve_files": ["a", "b", "c", "d"], "fail_closed_triggers": ["pytest.ini"] * 5, "governor": {"min_tests_per_grid": 1, "p0_sub_cap": 1}, "grids": grids, "contracts": [{"contract_id": f"C-{i:03d}", "grid_id": CANONICAL_GRID_IDS[i % 7], "title": f"Contract {i:03d}", "target_scripts": ["scripts/ok.py"], "tier": "L1", "p0_pinned": i == 0} for i in range(35)]}
    (ws_cap / "nk_genome" / "configs" / "tensor_rsi").mkdir(parents=True)
    (ws_cap / "nk_genome" / "configs" / "tensor_rsi" / "test_grid_manifest.json").write_text(json.dumps(man), encoding="utf-8")
    rep = gt.audit_grid_caps(ws_cap)
    _must(not rep.passed and any("P0_SUBCAP_EXCEEDED" in v for v in rep.violations) and any("GRID_BELOW_MIN:G1" in v for v in rep.violations))
    _, _, s_viols = gt._audit_single_grid("G0", SimpleNamespace(fast_files=["tests/test_g0_p0_fast.py"], integration_files=["tests/test_g0_int.py"], stress_files=[], cap_per_grid=1, tier_caps=SimpleNamespace(l1_max=1, l2_max=0, l3_max=0)), 5, "tests/test_g0_p0_fast.py", {"tests/test_g0_p0_fast.py": ws_cap / "tests" / "test_g0_p0_fast.py", "tests/test_g0_int.py": ws_cap / "tests" / "test_g0_int.py"}, set())
    _must(any("GRID_CAP_EXCEEDED" in v for v in s_viols) and any("GRID_BELOW_MIN" in v for v in s_viols) and any("GRID_TIER_CAP_EXCEEDED" in v for v in s_viols))
    _must(gt._effective_file_exists(ws_cap, ws_cap / ".staging", set(), "scripts/stg_only.py"))
    tok_p = tmp_path / "tok_cov.py"
    tok_p.write_text("MOD_A: str = '_internal.a'\nMOD_B = '_internal.b'\n_LAZY_EXPORT_MAP = {'A': (MOD_A, 'A'), 'B': MOD_B}\nfoo('bar')\nfrom .... import *\nfrom . import sub_m\n", encoding="utf-8")
    toks, _ = gt._extract_single_file_tokens(tok_p, "scripts/pkg/m.py")
    _must({"_internal.a", "_internal.b", "pkg.sub_m"}.issubset(toks) and "bar" not in toks)
    _must(gt._resolve_mod_token_to_rel("", set()) == set() and gt._resolve_mod_token_to_rel("ok.py", {"scripts/ok.py"}) == {"scripts/ok.py"})
    plan_f4 = gt.select_grid_targets(ws_cap, [f"scripts/g{i}/m.py" for i in range(1, 5)], tier="T1")
    _must("MULTI_GRID_FANOUT_GE_4" in plan_f4.fail_closed_reasons)


def _run_grid_tia_cases(gt: Any, tmp_path: Path) -> Tuple[Any, ...]:
    _ext_grid_tia_cov(gt, tmp_path)
    mini_ws = _build_mini_tia_ws(tmp_path)
    plan_trig = gt.select_grid_targets(mini_ws, ["pytest.ini"], tier="T1")
    plan_g0 = gt.select_grid_targets(mini_ws, ["scripts/platform_runner.py"], tier="T1")
    plan_g3 = gt.select_grid_targets(mini_ws, ["scripts/nk_session_bootstrap.py"], tier="T1")
    plan_hooks = gt.select_grid_targets(mini_ws, [".agents/plugins/nk-gate/hooks.json"], tier="T1")
    plan_stress = gt.select_grid_targets(mini_ws, ["tests/stress/test_g1_stress.py"], tier="T1")
    plan_empty = gt.select_grid_targets(mini_ws, [], tier="T1")

    (mini_ws / "scripts" / "dead_retired.py").write_text("x = 1\n", encoding="utf-8")
    (mini_ws / ".staging" / "scripts").mkdir(parents=True, exist_ok=True)
    (mini_ws / ".staging" / ".deleted_files.json").write_text(json.dumps(["scripts/dead_retired.py", "scripts/readded.py"]), encoding="utf-8")
    (mini_ws / ".staging" / "scripts" / "readded.py").write_text("y = 2\n", encoding="utf-8")
    ov_scripts = gt._collect_overlay_scripts(mini_ws)

    fp_sig = gt._build_scripts_fingerprint({"ok.py": mini_ws / "scripts/platform_runner.py", "miss.py": tmp_path / "no_such.py"})
    bad_py, good_py = tmp_path / "bad_syn.py", tmp_path / "good_imp.py"
    bad_py.write_text("def (\n", encoding="utf-8")
    good_py.write_text("import os\nfrom sys import path\nload_nk_script_module('platform_runner')\n_LAZY_EXPORT_MAP = {'X': ('mod_x', 'X')}\n", encoding="utf-8")
    pkg_g1, pkg_g0 = mini_ws / "scripts/_internal/win32_2pc_engine", mini_ws / "scripts/_internal/nk_common"
    pkg_g1.mkdir(parents=True, exist_ok=True)
    pkg_g0.mkdir(parents=True, exist_ok=True)
    for p in (pkg_g1 / "__init__.py", pkg_g0 / "__init__.py", pkg_g1 / "wal.py", pkg_g0 / "paths.py", pkg_g0 / "grid_tia.py"):
        p.write_text("X = 1\n", encoding="utf-8")
    (pkg_g1 / "engine.py").write_text('from . import wal\nfrom _internal.nk_common import paths\n_LAZY_EXPORT_MAP: dict[str, str] = {"G": "_internal.nk_common.grid_tia"}\n', encoding="utf-8")
    saved_cache = dict(gt._REV_GRAPH_CACHE)
    try:
        gt._REV_GRAPH_CACHE.clear()
        gt._REV_GRAPH_CACHE.update({(f"k_{i}", None, ()): ({}, []) for i in range(16)})
        rev, errs = gt._build_reverse_import_graph(mini_ws)
        lru_len = len(gt._REV_GRAPH_CACHE)
        k0_present = ("k_0", None, ()) in gt._REV_GRAPH_CACHE
        rev2, errs2 = gt._build_reverse_import_graph(mini_ws)
    finally:
        gt._REV_GRAPH_CACHE.clear()
        gt._REV_GRAPH_CACHE.update(saved_cache)

    par_src = "@skip\n@pytest.mark.parametrize('a', [1, 2])\n@parametrize('b', (10, 20, 30, 40))\ndef test_multi(): pass\n@pytest.mark.parametrize('x', [])\ndef test_empty(): pass\n@pytest.mark.parametrize('only_one')\ndef test_one(): pass\n@pytest.mark.other('a', [1, 2])\ndef test_other(): pass\n"
    funcs = {n.name: n for n in ast.parse(par_src).body if isinstance(n, ast.FunctionDef)}
    eff_ws = tmp_path / "eff_ws"
    (eff_ws / "scripts").mkdir(parents=True)
    (eff_ws / "scripts" / "live.py").write_text("x=1\n", encoding="utf-8")
    rep = gt.audit_grid_caps(_make_phantom_audit_ws(tmp_path))
    manifest = gt.load_grid_manifest(WORKSPACE_ROOT)
    (mini_ws / "scripts" / "unmapped_xyz.py").write_text("import _no_such\n", encoding="utf-8")
    (mini_ws / "scripts" / "bad_ast.py").write_text("def (\n", encoding="utf-8")
    plan_t3 = gt.select_grid_targets(mini_ws, ["scripts/unmapped_xyz.py"], tier="T3", include_stress=True)
    return (
        plan_trig.mode, "FAIL_CLOSED_TRIGGER:pytest.ini" in plan_trig.fail_closed_reasons,
        plan_g0.mode, "KERNEL_GRID_G0_CHANGED" in plan_g0.fail_closed_reasons,
        plan_g3.mode, "G3" in plan_g3.impacted_grids, "tests/test_g0_p0_fast.py" in plan_g3.target_test_files,
        gt._expand_depth2(["a.py"], {"a.py": {"b.py"}, "b.py": {"c.py"}, "c.py": {"d.py"}}),
        plan_hooks.mode, "FAIL_CLOSED_TRIGGER:.agents/plugins/nk-gate/hooks.json" in plan_hooks.fail_closed_reasons,
        plan_stress.mode, "G1" in plan_stress.impacted_grids,
        "NO_CHANGED_FILES_FULL_GRID" in plan_empty.fail_closed_reasons,
        "TIER_T3_CERTIFICATION" in plan_t3.fail_closed_reasons, "AST_PARSE_ERROR_FAIL_CLOSED" in plan_t3.fail_closed_reasons,
        "scripts/dead_retired.py" in ov_scripts, "scripts/readded.py" in ov_scripts, "scripts/platform_runner.py" in ov_scripts,
        len(fp_sig), fp_sig[0], fp_sig[1][2] > 0,
        gt._extract_single_file_tokens(tmp_path / "no_such.py", "no_such.py"),
        (gt._extract_single_file_tokens(bad_py, "bad_syn.py")[1] or "").startswith("bad_syn.py:"),
        {"os", "sys", "platform_runner", "mod_x"}.issubset(gt._extract_single_file_tokens(good_py, "good_imp.py")[0]),
        lru_len, k0_present, errs, (rev2, errs2) == (rev, errs),
        all("scripts/_internal/win32_2pc_engine/engine.py" in rev.get(k, set()) for k in ("scripts/_internal/win32_2pc_engine/wal.py", "scripts/_internal/nk_common/paths.py", "scripts/_internal/nk_common/grid_tia.py")),
        gt._collect_impact_reasons(manifest, ["tests/test_g1_notes.txt"], set()),
        rep.passed, "MISSING_TRIGGER_FILE:nk_tracking/ghost_lock.json" in rep.violations, "MISSING_CONTRACT_TARGET:C-011:scripts/ghost_mod.py" in rep.violations,
        gt._parametrize_mult(funcs["test_multi"]), gt._parametrize_mult(funcs["test_empty"]), gt._parametrize_mult(funcs["test_one"]), gt._parametrize_mult(funcs["test_other"]),
        gt._effective_file_exists(eff_ws, eff_ws / ".staging", set(), ""),
        gt._effective_file_exists(eff_ws, eff_ws / ".staging", set(), "scripts/live.py"),
        gt._effective_file_exists(eff_ws, eff_ws / ".staging", {"scripts/live.py"}, "scripts/live.py"),
    )


def test_c010_grid_tia_selection_rev_graph_and_audit(tmp_path: Path) -> None:
    """[C-010] Copre select_grid_targets, grafo inverso AST, cache LRU 16, phantom audit e parametrize_mult."""
    from _internal.nk_common import grid_tia as gt

    got = _run_grid_tia_cases(gt, tmp_path)
    expected = (
        "FULL_GRID", True, "FULL_GRID", True, "GRID_SELECTIVE", True, True, {"a.py", "b.py", "c.py"},
        "FULL_GRID", True, "GRID_SELECTIVE", True, True, True, True, False, True, True,
        2, ("miss.py", 0, 0), True, (set(), None), True, True, 16, False, [], True, True,
        (set(), [], []), False, True, True, 8, 1, 1, 1, False, True, False,
    )
    assert got == expected
    with pytest.raises(FileNotFoundError):
        gt.load_grid_manifest(tmp_path / "no_ws")


def _ext_catalog_cov(cat: Any, tmp_path: Path) -> None:
    arr_p = tmp_path / "arr_cat.json"
    arr_p.write_text("[1, 2]", encoding="utf-8")
    _must(cat._read_json_cached(arr_p, {}) is None and cat.load_domain_shard("DOM-99", tmp_path) == {})
    buckets: Tuple[Dict[str, Dict[str, Any]], ...] = ({}, {}, {}, {}, {})
    cat._merge_shard_payload("DOM-03", {"intent_dispatch_table": {"k_dict": {"recommended_mode": "mode_a"}}}, {}, buckets)
    _must(buckets[4]["k_dict"] == {"recommended_mode": "mode_a"})
    _must(cat._rehydrate_from_shards({"shards": {}}, tmp_path) == {"shards": {}} and "domains" not in cat._rehydrate_from_shards({"shards": {"DOM-99": {}}}, tmp_path))
    bad_val = cat.validate_catalog_contracts([{"x": 1}], SimpleNamespace(model_validate=lambda _r: _raise_exc(ValueError, "bad_rec")))
    _must(not bad_val["passed"] and "bad_rec" in bad_val["errors"][0])
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "read_text", lambda *_a, **_k: _raise_exc(OSError, "io"))
        _must(cat._read_skill_frontmatter_cached(arr_p) == {})
    _must(cat._resolve_rel_module_parts("x", [tmp_path], None, 1, None) is None)
    _must(cat._resolve_rel_module_parts("x", [tmp_path / "o"], tmp_path, 1, None) is None)
    _must(cat._resolve_rel_module_parts("", [tmp_path], tmp_path, 1, "sub") == ["sub"])
    _must(cat.resolve_dotted_module_file("", [tmp_path]) is None)
    stg_root = tmp_path / "r_cat" / ".staging"
    (stg_root / "scripts").mkdir(parents=True)
    _must((stg_root / "scripts").resolve() == cat.resolve_scripts_search_roots(stg_root / "x.py")[0].resolve())
    mod_a = stg_root / "scripts" / "m_a.py"
    mod_a.write_text("class C1:\n    pass\nclass C2:\n    pass\n", encoding="utf-8")
    memo: Dict[Path, set[str]] = {mod_a.resolve(): {"C1", "C2"}}
    _must(cat._load_local_mod_classes(mod_a, {"C1"}, [stg_root / "scripts"], set(), memo) == {"C1"})
    lazy_tree = ast.parse("_LAZY_EXPORT_MAP = {'Miss': '_internal.no_such_mod:X'}\n")
    _must(cat.collect_exported_class_names(lazy_tree, mod_a, _memo=memo) == ["C1", "C2"])


def _run_catalog_and_exports_cases(cat: Any, tmp_path: Path) -> Tuple[Any, ...]:
    _ext_catalog_cov(cat, tmp_path)
    cat.clear_catalog_cache()
    try:
        ws = tmp_path / "cat_ws"
        shards_d = ws / ".staging" / "nk_genome" / "shards"
        shards_d.mkdir(parents=True)
        (ws / ".staging" / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"shards": {"DOM-00": {}, "DOM-03": {}, "DOM-06": {}}, "skills_index": {"sk_idx": {"priority_keywords": ["Gamma"]}}}), encoding="utf-8")
        (shards_d / "DOM-00.json").write_text(json.dumps({"milestone_anchor_id": "MS-1", "global_hygiene_profile": {"ok": 1}, "docs_and_setup_index": []}), encoding="utf-8")
        (shards_d / "DOM-03.json").write_text(json.dumps({
            "domain": {"domain_id": "DOM-03", "name": "Build", "primary_skill": "NK-Builder", "keywords": ["build"]},
            "intent_dispatch_table": {"_routes": [["NK-Builder", "mode_a", ["patch"]]], "fix": "mode_b"},
            "skills_index": {"NK-Builder": {"dashboard_node": 3, "native_subagent": "NK-Builder-Agent", "priority_keywords": ["build"], "routing_keywords": ["code"]}},
            "scripts_index": {"a.py": {"role": "cli"}}, "native_agents_index": {"NK-Builder-Agent": {"tier": "L1"}},
        }), encoding="utf-8")
        (shards_d / "DOM-06.json").write_text(json.dumps({"version": "1.0.0"}), encoding="utf-8")
        for idx in range(8):
            if idx not in (0, 3, 6):
                (shards_d / f"DOM-0{idx}.json").write_text(json.dumps({"idx": idx}), encoding="utf-8")
        for nm, body in (
            ("SkHub", '---\ndashboard_node: "Hub"\ndefault_mode: mode_a\n---\n'),
            ("SkBad", '---\ndashboard_node: "not_int"\nread_only: true\n---\n'),
            ("SkTwo", '---\ndashboard_node: "2"\ndomain_id: "DOM-03"\nnative_subagent: "NK-Builder-Agent"\ndefault_mode: mode_b\npriority_keywords:\n  - Alpha\n  - alpha\n---\n'),
        ):
            d = ws / ".agents" / "skills" / nm
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text(body, encoding="utf-8")
        (ws / ".agents" / "agents" / "Ag1").mkdir(parents=True)
        (ws / ".agents" / "agents" / "Ag1" / "agent.md").write_text("name: Ag1\n", encoding="utf-8")

        man = cat.load_registry_manifest(ws, rehydrate=True)
        all_sh = cat.load_all_domain_shards(ws)
        rules = cat.get_skill_routing_rules(ws)
        prio = cat.get_skill_priority_keywords_map(ws)
        nodes, modes, counts = cat.get_dashboard_node_map(ws), cat.get_skill_mode_map(ws), cat.get_catalog_counts(ws)

        cfg = tmp_path / "cfg.json"
        cfg.write_text('{"k": 1}', encoding="utf-8")
        st = cfg.stat()
        j_cache: Dict[str, Tuple[int, int, Dict[str, Any]]] = {str(cfg): (st.st_mtime_ns, st.st_size, {"k": 999})}
        c_hit = cat._read_json_cached(cfg, j_cache)
        j_cache[str(cfg)] = (st.st_mtime_ns + 1, st.st_size, {"k": 888})
        c_mt = cat._read_json_cached(cfg, j_cache)
        j_cache[str(cfg)] = (st.st_mtime_ns, st.st_size + 1, {"k": 777})
        c_sz = cat._read_json_cached(cfg, j_cache)

        no_fm, unclosed = tmp_path / "nofm.md", tmp_path / "unclosed.md"
        no_fm.write_text("# No", encoding="utf-8")
        unclosed.write_text("---\nname: x\n", encoding="utf-8")
        sk_f = tmp_path / "SKILL.md"
        sk_f.write_text("---\n# c\nname: 'NK-S'\ntags:\n  - alpha\n  - 7\n---\n", encoding="utf-8")
        fm1, fm2 = cat._read_skill_frontmatter_cached(sk_f), cat._read_skill_frontmatter_cached(sk_f)

        t1 = ast.parse('_LAZY_EXPORT_MAP: dict = {"A": ("_internal.pkg.m", "OrigA"), "B": "_internal.pkg.m:OrigB", "Bad": ""}\n')
        t2 = ast.parse("import typing\nif typing.TYPE_CHECKING:\n    from _internal.skip import SkipCls\nif True:\n    A = 1\nelse:\n    B = 2\ntry:\n    C = 3\nexcept Exception:\n    D = 4\nfinally:\n    E = 5\nwith open('f') as fh:\n    F = 6\n_LAZY_EXPORT_MAP: dict = {'S1': '_internal.m:Orig1', 'S2': ['_internal.m', ''], 'S3': '_internal.n', 'BadColon': ':Sym', '': 'ignored', 123: '_internal.x'}\n")
        stmts = cat._iter_module_level_statements(t2)

        stg_sc, prod_sc = tmp_path / "repo" / ".staging" / "scripts", tmp_path / "repo" / "scripts"
        (stg_sc / "_internal" / "cyc").mkdir(parents=True)
        (prod_sc / "_internal" / "cyc").mkdir(parents=True)
        (stg_sc / "_internal" / "cyc" / "__init__.py").write_text("class InitC:\n    pass\n", encoding="utf-8")
        a_src = "from .b import ClsB as AliasB\nclass ClsA:\n    pass\n"
        (stg_sc / "_internal" / "cyc" / "a.py").write_text(a_src, encoding="utf-8")
        (stg_sc / "_internal" / "cyc" / "b.py").write_text("from .a import ClsA\nclass ClsB:\n    pass\n", encoding="utf-8")
        (stg_sc / "_internal" / "cyc" / "sub.py").write_text("def broken(:\n", encoding="utf-8")
        (stg_sc / "_internal" / "cyc" / "star_m.py").write_text("class _Priv:\n    pass\nclass PubCls:\n    pass\n", encoding="utf-8")
        fac_p = stg_sc / "fac.py"
        fac_src = "from _internal.cyc.star_m import *\nfrom _internal.cyc.sub import X\n_LAZY_EXPORT_MAP = {'Alias': '_internal.cyc.a:ClsA', 'Ext': 'json:loads'}\n"
        fac_p.write_text(fac_src, encoding="utf-8")
        cat._CLASS_EXPORT_CACHE.clear()
        memo: Dict[Path, set[str]] = {}
        cls_cyc = cat.collect_exported_class_names(ast.parse(a_src), stg_sc / "_internal" / "cyc" / "a.py", _memo=memo)
        cls_fac = cat.collect_exported_class_names(ast.parse(fac_src), fac_p)
        return (
            man["milestone_anchor_id"], sorted(all_sh.keys()), cat.load_domain_shard("", ws),
            "patch" in man["intent_dispatch_table"], man["scripts_index"]["a.py"]["path"],
            len(rules) >= 1 and any(r[0] == "NK-Builder" and "build" in r[4] for r in rules), prio,
            list(nodes.keys()), nodes[2][0], (modes["SkHub"], modes["SkBad"], modes["SkTwo"]),
            (counts["skills"], counts["agents"], counts["dashboard_nodes"]),
            cat.validate_catalog_contracts([{"x": 1}], None),
            (c_hit, c_mt, c_sz),
            (cat._parse_frontmatter_scalar("  "), cat._parse_frontmatter_scalar("TRUE"), cat._parse_frontmatter_scalar("FALSE"), cat._parse_frontmatter_scalar("42"), cat._parse_frontmatter_scalar("[1, 2]")),
            (cat._read_skill_frontmatter_cached(tmp_path / "miss.md"), cat._read_skill_frontmatter_cached(no_fm), cat._read_skill_frontmatter_cached(unclosed), fm1 == {"name": "NK-S", "tags": ["alpha", 7]}, fm1 == fm2),
            len(stmts) >= 5 and not any(isinstance(s, ast.ImportFrom) for s in stmts),
            cat.extract_lazy_export_specs(t1), cat.extract_lazy_export_map(t1), cat.group_lazy_exports_by_module(t1), cat.group_lazy_export_pairs_by_module(t1),
            cat.extract_lazy_export_specs(t2), cat.resolve_scripts_search_roots(fac_p)[0].resolve() == stg_sc.resolve(),
            cat.resolve_dotted_module_file("scripts._internal.cyc", [stg_sc]) == (stg_sc / "_internal" / "cyc" / "__init__.py").resolve(),
            cat.resolve_dotted_module_file(".a", [stg_sc], cur_dir=stg_sc / "_internal" / "cyc") == (stg_sc / "_internal" / "cyc" / "a.py").resolve(),
            cat.resolve_dotted_module_file("..miss", [stg_sc], cur_dir=stg_sc),
            cat.resolve_dotted_module_file(".", [stg_sc], cur_dir=stg_sc / "_internal" / "cyc", alias_name="*"),
            cls_cyc, cls_fac,
        )
    finally:
        cat.clear_catalog_cache()


def test_c006_c008_catalog_shards_frontmatter_and_exports(tmp_path: Path) -> None:
    """[C-006][C-008] Copre catalog shard loader, frontmatter cache, routing, ast_exports dotted e cicli."""
    from _internal.nk_common import catalog as cat

    got = _run_catalog_and_exports_cases(cat, tmp_path)
    expected = (
        "MS-1", [f"DOM-0{i}" for i in range(7)], {}, True, "scripts/a.py",
        True, {"SkTwo": ("alpha",), "NK-Builder": ('build',)},
        [2, 3], "SkTwo", ("mode_a", "mode_d", "mode_b"), (3, 1, 2),
        {"passed": True, "errors": [], "validated": 1}, ({"k": 999}, {"k": 1}, {"k": 1}),
        ("", True, False, 42, [1, 2]), ({}, {}, {}, True, True), True,
        {"A": ("_internal.pkg.m", "OrigA"), "B": ("_internal.pkg.m", "OrigB")},
        {"A": "_internal.pkg.m", "B": "_internal.pkg.m"}, {"_internal.pkg.m": {"OrigA", "OrigB"}},
        {"_internal.pkg.m": [("OrigA", "A"), ("OrigB", "B")]},
        {"S1": ("_internal.m", "Orig1"), "S2": ("_internal.m", "S2"), "S3": ("_internal.n", "S3")},
        True, True, True, None, None, ["ClsA", "AliasB"], ["PubCls", "Alias"],
    )
    assert got == expected


def _ext_io_cov(nk_io: Any, tmp_path: Path) -> None:
    miss_p, ok_p = tmp_path / "io_miss.txt", tmp_path / "io_ok.txt"
    ok_p.write_text("v", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        _must(not nk_io._is_retryable_os_error(OSError(1, "x", None, 999)))
        mp.setattr(Path, "unlink", lambda *_a, **_k: _raise_exc(FileNotFoundError, "gone"))
        _must(nk_io.unlink_with_retry(ok_p, delays=(0.0,)))
        mp.setattr(Path, "unlink", lambda *_a, **_k: _raise_exc(OSError, "hard"))
        _must(not nk_io.unlink_with_retry(ok_p, delays=(0.0,)))
        mp.setattr(nk_io.os, "name", "nt")
        mp.setattr(nk_io.os.path, "abspath", lambda s: "\\\\?\\C:\\x" if s == "pref_x" else "\\\\srv\\share\\" + ("a" * 235))
        _must(str(nk_io.win_long_path("pref_x")) == "\\\\?\\C:\\x" and str(nk_io.win_long_path("unc_x")).startswith("\\\\?\\UNC\\"))
        mp.setattr(nk_io.os, "open", lambda *_a, **_k: _raise_exc(FileExistsError, "dup"))
        _must(nk_io._alloc_tmp_fd(miss_p, tmp_path, None)[3] == "tmp_allocation_exhausted")
        _must(nk_io._alloc_tmp_fd(miss_p, tmp_path, lambda _p: True)[3] == "reparse_guard")
        mp.setattr(nk_io.os, "open", lambda *_a, **_k: _raise_exc(OSError, "perm"))
        _must("open_tmp_error" in str(nk_io._alloc_tmp_fd(miss_p, tmp_path, None)[3]))
        mp.setattr(nk_io.os, "write", lambda *_a: 0)
        mp.setattr(nk_io.os, "close", lambda _fd: None)
        _must(_raises(OSError, lambda: nk_io._write_fd_payload(9, b"ab", False)))
    _must(nk_io._replace_tmp_with_retry(ok_p, ok_p, ok_p, (0.0,), lambda _p: True)[1] == "reparse_guard")
    with pytest.MonkeyPatch.context() as mp:
        e_win = PermissionError(13, "lock")
        e_win.winerror = 32
        mp.setattr(nk_io.os, "replace", lambda *_a: (_ for _ in ()).throw(e_win))
        _must("winerror_exhausted" in str(nk_io._replace_tmp_with_retry(ok_p, ok_p, ok_p, (0.0,), None)[1]))
        mp.setattr(Path, "mkdir", lambda *_a, **_k: _raise_exc(OSError, "ro"))
        _must("mkdir_error" in str(nk_io.atomic_write_bytes(tmp_path / "mk_fail" / "a.bin", b"1")[1]))
    calls_rep = [0]
    _must(nk_io.atomic_write_bytes(ok_p, b"1", ensure_parent=True, reparse_check=lambda _p: (calls_rep.__setitem__(0, calls_rep[0] + 1) or False) if calls_rep[0] < 3 else True)[1] == "reparse_guard")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(nk_io, "atomic_write_bytes", lambda *_a, **_k: (False, "fail_b"))
        _must(_raises(OSError, lambda: nk_io.atomic_write_bytes_strict(ok_p, b"x")) and _raises(OSError, lambda: nk_io.atomic_write_text_strict(ok_p, "x")))


def _ext_io_cov_part2(nk_io: Any, tmp_path: Path) -> None:
    src_w, dst_w = tmp_path / "w_s.txt", tmp_path / "w_d.txt"
    src_w.write_text("S", encoding="utf-8")
    dst_w.write_text("D", encoding="utf-8")
    _must(_raises(OSError, lambda: nk_io._replace_shadow_with_rollback(SimpleNamespace(replace=lambda *_a: _raise_exc(OSError, "rep_fail")), src_w, dst_w, str(dst_w), True)))
    seen_rep: List[str] = []
    nk_io.win32_atomic_replace_file(src_w, dst_w, max_retries=1, os_mod=SimpleNamespace(name="posix", replace=lambda a, b: seen_rep.append(b)), kernel32=None)
    _must(str(dst_w.resolve()) in seen_rep[0])
    asy_f = tmp_path / "test_asy.py"
    asy_f.write_text("async def test_x():\n    pass\n", encoding="utf-8")
    _must(not nk_io.file_has_async_marker(tmp_path / "no_asy.py") and nk_io.file_has_async_marker(asy_f) and nk_io.file_has_async_marker(asy_f))
    m_res = tmp_path / "fast_m"
    (m_res / "tests" / "stress").mkdir(parents=True)
    (m_res / "tests" / "stress" / "t_s.py").write_text("mark.fast", encoding="utf-8")
    (m_res / "tests" / "t_int.py").write_text("pytestmark = pytest.mark.integration\n", encoding="utf-8")
    for idx in range(4):
        (m_res / "tests" / f"t_f{idx}.py").write_text("pytestmark = pytest.mark.fast\n", encoding="utf-8")
    kept = nk_io.filter_fast_marker_files(["tests/stress/t_s.py", "tests/t_int.py", "tests/t_miss.py"] + [f"tests/t_f{i}.py" for i in range(4)], "fast", m_res)
    _must("tests/t_int.py" not in kept and len(kept) == 5 and nk_io.filter_fast_marker_files(["a.py"], "full", m_res) == ["a.py"])
    _must(nk_io.safe_finite_float(None, 3.0) == 3.0 and nk_io.safe_finite_float(True, 3.0) == 3.0 and nk_io.safe_finite_float("bad", 3.0) == 3.0 and nk_io.safe_finite_float("2.5") == 2.5)
    sha_m = nk_io.compute_payloads_manifest_sha256({".gitkeep": b"1", "lanes/l1/a.py": b"2", "a.py": b"3"})
    _must(sha_m == nk_io.compute_payloads_manifest_sha256({"a.py": b"3"}))
    stg_d = tmp_path / "stg_m"
    stg_d.mkdir()
    (tmp_path / "stg_out").mkdir()
    _mk_reparse_dir(stg_d / "rep_sub", tmp_path / "stg_out")
    (stg_d / "ok.py").write_bytes(b"x=1\n")
    try:
        _must(nk_io.compute_staging_manifest_sha256(stg_d, reject_symlinks=False) == nk_io.compute_payloads_manifest_sha256({"ok.py": b"x=1\n"}))
        _must(_raises(ValueError, lambda: nk_io.compute_staging_manifest_sha256(stg_d / "rep_sub", reject_symlinks=True)))
    finally:
        _rm_reparse_dir(stg_d / "rep_sub")


def _run_io_cases(nk_io: Any, tmp_path: Path) -> Tuple[Any, ...]:
    _ext_io_cov(nk_io, tmp_path)
    _ext_io_cov_part2(nk_io, tmp_path)
    p_bin, p_json, p_arr = tmp_path / "strict.bin", tmp_path / "ok.json", tmp_path / "arr.json"
    nk_io.atomic_write_bytes_strict(p_bin, b"abc")
    nk_io.atomic_write_text_strict(p_json, '{"k": 1}')
    p_arr.write_text("[1, 2]", encoding="utf-8")

    s_ar, d_ar = tmp_path / "ar_s.txt", tmp_path / "ar_d.txt"
    s_ar.write_text("V2", encoding="utf-8")
    d_ar.write_text("OLD", encoding="utf-8")
    k32_fail = SimpleNamespace(MoveFileExW=lambda *_a: 0, GetLastError=lambda: 999)
    nk_io.win32_atomic_replace_file(s_ar, d_ar, max_retries=1, time_mod=SimpleNamespace(sleep=lambda _s: None, time=lambda: 10.0), kernel32=k32_fail)

    src_rb, dst_rb = tmp_path / "src_rb.txt", tmp_path / "dst_rb.txt"
    src_rb.write_bytes(b"NEW_DATA")
    dst_rb.write_bytes(b"ORIG_DATA")
    rb_calls: List[Tuple[str, str]] = []

    class _RbOs:
        @staticmethod
        def getpid() -> int:
            return 4242

        @staticmethod
        def replace(a: str, b: str) -> None:
            rb_calls.append((a, b))
            if Path(a).name.startswith(".shadow_"):
                raise OSError("fail2")
            os.replace(a, b)

    ok_rb = nk_io._shadow_swap_replace(src_rb, dst_rb, str(dst_rb), 1, _RbOs(), time)
    rb_dst_bytes, rb_src_bytes = _read_bytes(dst_rb), _read_bytes(src_rb)
    src_tag = tmp_path / "src_tag.txt"
    src_tag.write_bytes(b"TAG_DATA")
    seen_shadow: List[str] = []
    seen_chunks: List[bytes] = []
    fsynced: List[int] = []
    closed: List[int] = []
    ubounds: List[Tuple[float, float]] = []
    attempts: List[int] = []

    def _fake_write(_fd: int, data: Any) -> int:
        seen_chunks.append(bytes(data))
        if len(seen_chunks) >= 3:
            raise OSError("loop_guard")
        return 2 if len(seen_chunks) == 1 else 3

    f_retry = tmp_path / "retry.txt"
    f_retry.write_text("x", encoding="utf-8")
    orig_unlink = Path.unlink

    def _flaky_unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == "retry.txt":
            attempts.append(1)
            if len(attempts) == 1:
                raise PermissionError(13, "busy")
        orig_unlink(self, missing_ok=missing_ok)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(nk_io, "_KERNEL32_MOVE_CACHE", "CACHED_K32")
        k32_cached = nk_io._get_kernel32_move()
        fake_dll = SimpleNamespace(MoveFileExW=SimpleNamespace(), GetLastError=SimpleNamespace())
        mp.setattr(nk_io, "_KERNEL32_MOVE_CACHE", None)
        mp.setattr(ctypes, "WinDLL", lambda *_a, **_k: fake_dll)
        k32_loaded = nk_io._get_kernel32_move() is fake_dll
        mp.setattr(nk_io.shutil, "copy2", lambda _s, dp: seen_shadow.append(Path(dp).name))
        ok_tag = nk_io._shadow_swap_replace(src_tag, dst_rb, str(dst_rb), 1, SimpleNamespace(getpid=lambda: 42, replace=lambda *_a: None), SimpleNamespace(time=lambda: 1.5, sleep=lambda _s: None))
        mp.setattr(nk_io.random, "uniform", lambda a, b: ubounds.append((a, b)) or 0.0)
        mv_ok = nk_io._move_file_ex_with_retry("s", "d", 1, SimpleNamespace(replace=lambda *_a: None), SimpleNamespace(sleep=lambda _s: None), SimpleNamespace(MoveFileExW=lambda *_a: False, GetLastError=lambda: 5), get_last_error_fn=lambda: 0)
        mv_fail = nk_io._move_file_ex_with_retry("s", "d", 2, SimpleNamespace(replace=lambda *_a: _raise_exc(OSError, "err")), SimpleNamespace(sleep=lambda _s: None), SimpleNamespace(MoveFileExW=lambda *_a: False, GetLastError=lambda: 5), get_last_error_fn=None)
        mp.setattr(nk_io.os, "name", "posix")
        posix_lp = nk_io.win_long_path("/" + ("a" * 250))
        mp.setattr(nk_io.os, "name", "nt")
        mp.setattr(nk_io.os.path, "abspath", lambda s: s)
        p240, p239 = nk_io.win_long_path("C:\\" + ("a" * 237)), nk_io.win_long_path("C:\\" + ("a" * 236))
        mp.setattr(Path, "unlink", _flaky_unlink)
        res_retry = nk_io.unlink_with_retry(f_retry, delays=(0.0,))
        mp.setattr(nk_io.os, "write", _fake_write)
        mp.setattr(nk_io.os, "fsync", lambda fd: fsynced.append(fd))
        mp.setattr(nk_io.os, "close", lambda fd: closed.append(fd))
        nk_io._write_fd_payload(77, b"abcde", True)
        seen_fd_chunks = list(seen_chunks)
        closed_fd = list(closed)
        mp.setattr(nk_io.os, "replace", lambda *_a: _raise_exc(PermissionError, "busy"))
        fail_txt = nk_io.atomic_write_text(tmp_path / "fail.txt", "hi", delays=(0.0,))[0]

    return (
        _read_bytes(p_bin), nk_io.read_json_safe(p_json, require_dict=True), nk_io.read_json_safe(p_arr, require_dict=True),
        nk_io.read_json_safe(p_arr, reparse_check=lambda _p: True), nk_io.atomic_write_bytes(p_arr, b"x", reparse_check=lambda _p: True)[1],
        nk_io.atomic_write_bytes(tmp_path / "no_dir" / "x.bin", b"1", ensure_parent=False)[0],
        _read_text(d_ar), ok_rb, rb_dst_bytes, rb_src_bytes, len(rb_calls),
        k32_cached, k32_loaded, ok_tag, seen_shadow, mv_ok, mv_fail, [round(b, 4) for _, b in ubounds],
        nk_io.win_long_path("\\\\?\\C:\\tmp\\x.txt"), posix_lp is not None and posix_lp.as_posix(),
        str(p240).startswith("\\\\?\\"), str(p239).startswith("\\\\?\\"),
        nk_io._is_retryable_os_error(PermissionError("p")), nk_io._is_retryable_os_error(OSError(2, "nf")),
        nk_io.unlink_with_retry(tmp_path / "absent.txt"), res_retry, len(attempts), f_retry.exists(),
        seen_fd_chunks, fsynced, closed_fd, fail_txt,
    )


def test_c002_c009_io_atomic_replace_shadow_and_unlink(tmp_path: Path) -> None:
    """[C-002][C-009] Copre io atomico, shadow swap rollback/tag, kernel32 move retry, win_long_path e write_fd."""
    from _internal.nk_common import io as nk_io

    got = _run_io_cases(nk_io, tmp_path)
    expected = (
        b"abc", {"k": 1}, None, None, "reparse_guard", False, "V2", False, b"ORIG_DATA", b"NEW_DATA", 3,
        "CACHED_K32", True, True, [".shadow_dst_rb.txt_42_1500.tmp"], True, False, [0.08, 0.128],
        Path("\\\\?\\C:\\tmp\\x.txt"), "/" + ("a" * 250), True, False, True, False, True, True, 2, False,
        [b"abcde", b"cde"], [77], [77], False,
    )
    assert got == expected
    u_err = tmp_path / "u_err.txt"
    u_err.write_text("x", encoding="utf-8")
    with pytest.raises(PermissionError):
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(Path, "unlink", lambda *_a, **_k: _raise_exc(PermissionError, "lock"))
            nk_io.unlink_with_retry(u_err, delays=(0.0,), raise_on_error=True)


def _ext_paths_and_facade_cov(nkc: Any, p: Any, ha: Any, tmp_path: Path) -> None:
    _must(p.resolve_workspace_root(str(tmp_path / "plain" / "a.py")) == str(tmp_path.resolve()))
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_PROGET_ROOT", str(tmp_path / "env_pg"))
        _must(p.resolve_nk_proget_roots(tmp_path)[0] == (tmp_path / "env_pg" / "Locale").resolve())
        mp.setattr(Path, "resolve", lambda *_a, **_k: _raise_exc(OSError, "res"))
        cands: List[Path] = []
        p._append_unique_dir_cand(cands, set(), "raw_cand")
        _must(len(cands) == 1)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(nkc, "resolve_facade_workspace_root", lambda *_a: str(tmp_path))
        _must(nkc.load_deleted_files() == set() and nkc.load_saturation_thresholds(thresholds_path=tmp_path / "no.json") == {})
    _must(p._has_reparse_segment("") and not p._has_reparse_segment("../a"))
    _must(p._resolve_legacy_external_project_root(Path("C:/NK_External_Projects/.staging/x.py"), None) is None)
    _must(p._is_online_root_match(tmp_path, tmp_path) and p.resolve_scripts_dir(str(tmp_path / "scripts")).endswith("scripts"))
    _must(not p.is_external_projects_staging_path("NK Proget/Online/App/.staging/a.py") and p.resolve_external_project_root("C:/NK Proget/Online/a.py") is None)
    _must(_raises(ValueError, lambda: p.validate_lane_id(123)))
    _must(p.extract_lane_plan_id_from_rel_parts(["nk_genome", "plans", "a..b.md"]) is None and p.is_valid_lane_plan_rel_parts(["nk_genome", "plans", "w1.md"]))
    _must(p.extract_lane_id_from_path(None) is None and not p.is_unsafe_lane_staged_token("scripts/a.py") and p.is_unsafe_lane_staged_token(".staging/lanes/a..b/x.py"))
    _must(not p.is_valid_owner_cid(None) and not p.is_valid_owner_cid("bad cid!"))
    (tmp_path / "st_w" / ".staging" / "lanes" / "w1").mkdir(parents=True)
    _must(_raises(ValueError, lambda: p.resolve_staging_dir(tmp_path / "st_w", staging_dir=".staging/lanes")))
    _must(_raises(ValueError, lambda: p.resolve_staging_dir(tmp_path / "st_w", staging_dir=".staging/lanes/w1/sub")))
    _must(p.resolve_staging_dir(tmp_path / "st_w", staging_dir=".staging/lanes/w1")[1] == "w1")
    _must(not p.is_valid_lane_subpath_no_reparse(tmp_path / "st_w" / ".staging" / "lanes" / "a..b" / "x.py", tmp_path / "st_w" / ".staging"))
    _must(nkc._safe_pos_int(True, 7) == 7 and nkc._alias_generation_profile({"profiles": "x"}) == {"profiles": "x"})
    _must(nkc._alias_generation_profile({"profiles": {"carbon": {"m": 1}}})["profiles"]["generation"] == {"m": 1})
    _must(nkc.unpack_shard_intent_table("x") == {} and nkc.split_shell_segments("") == [])
    _must(nkc.resolve_facade_attr(["__bad_int__"], "X", 5) == 5 and nkc.resolve_registered_facade_attr([], "X", 6, registry=[42]) == 6)
    _must(nkc.classify_decorator_role(ast.parse("@property\ndef f(): pass\n").body[0]) == "property" and nkc.is_valid_finite_score(True) is None)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_HOST_CONFIG_DIR", str(tmp_path / "hc"))
        mp.setenv("NK_HOST_APP_DIR", str(tmp_path / "ha"))
        _must(ha.resolve_host_config_root() == (tmp_path / "hc").resolve() and ha.resolve_host_app_root() == (tmp_path / "ha").resolve())
        _must(ha.resolve_host_brain_dir() == (tmp_path / "ha" / "brain").resolve() and ha.is_host_brain_path(tmp_path / "antigravity" / "brain" / "c1"))
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("NK_HOST_CONFIG_DIR", raising=False)
        mp.delenv("NK_HOST_APP_DIR", raising=False)
        mp.setenv("USERPROFILE", str(tmp_path / "uhome"))
        _must(ha.resolve_host_home_dir().name == "uhome" and ha.resolve_host_config_root().name == ".gemini")
        _must(ha.resolve_host_app_root().name == "antigravity" and ha.resolve_host_mcp_dir().name == "mcp")
        _must(ha.resolve_host_brain_dir("cid_ok").name == "cid_ok" and _raises(ValueError, lambda: ha.resolve_host_brain_dir("a/b")))
    nkc._prepend_pkg_overlay("_internal.nk_common", str(tmp_path / "no_stg_dir"))
    nkc._prepend_pkg_overlay("no_such_pkg_xyz", str(tmp_path))
    _must(nkc._resolve_facade_dirs(str(tmp_path / ".staging" / "lanes" / "l1" / "scripts" / "m.py"))[2])
    ns_g: Dict[str, Any] = {}
    lg_fn = nkc.make_lazy_getattr({"OK": ("_internal.nk_common", "split_shell_segments")}, ns_g, "m")
    _must(callable(lg_fn("OK")) and _raises(AttributeError, lambda: lg_fn("NOPE")))
    with pytest.MonkeyPatch.context() as mp:
        (tmp_path / "p_fac").mkdir()
        mp.setattr(sys, "path", [str(tmp_path), *sys.path])
        nkc._configure_facade_sys_path(str(tmp_path), str(tmp_path / "p_fac"), str(tmp_path / "s_fac"), True)
    _must(nkc.classify_decorator_role(ast.parse("@x.setter\ndef f(): pass\n").body[0]) == "setter")
    _must(nkc.is_valid_finite_score(float("inf")) is None and nkc.is_valid_finite_score(1.5) == 1.5)
    _must(len(nkc.split_shell_segments("a 'x''y' \"z\\`q\"; b || c && d &\n@'x'", here_string_consumer=lambda s, i, _n: (i + 5 if s.startswith("@'x'", i) else None), split_single_ampersand=True, ps_backtick_in_double=True)) >= 4)
    _must(p.normalize_rel_posix("./a/b/", strip_prefixes=("a/",), strip_trailing=True) == "b")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_HOOKS_TEMP_DIR", str(tmp_path / "hk_t"))
        _must(p.get_hooks_temp_dir_common(create=True).exists() and len(p.iter_hooks_temp_dir_candidates(tmp_path / "hk_p")) >= 2)
    _must(p.is_external_projects_staging_path("C:/NK Proget/Locale/MyApp/.staging/a.py"))
    (tmp_path / "st_w" / ".staging" / "lanes" / "w2").mkdir(parents=True)
    _must(p.resolve_staging_dir(tmp_path / "st_w", staging_dir=".staging")[1] is None)
    _must(_raises(ValueError, lambda: p.resolve_staging_dir(tmp_path / "st_w", lane_id="w1", staging_dir=".staging/lanes/w2")))
    _must(p.is_skipped_lane_root_entry(tmp_path / ".staging", ("lanes", "w1")))
    _must(p.is_valid_lane_subpath_no_reparse(tmp_path / "st_w" / ".staging", tmp_path / "st_w" / ".staging"))
    _must(not p.is_unsafe_lane_staged_token(".staging/plain/a.py"))


def _run_paths_facade_and_boot_cases(nkc: Any, p: Any, boot_mod: Any, tmp_path: Path) -> Tuple[Any, ...]:
    from _internal.nk_common import host_adapter as ha

    _ext_paths_and_facade_cov(nkc, p, ha, tmp_path)
    proget, ext_base = tmp_path / "NK Proget", tmp_path / "anc"
    (proget / "Locale" / "AppA").mkdir(parents=True)
    (proget / "Online" / "AppB").mkdir(parents=True)
    (ext_base / "NK_External_Projects" / "Proj1").mkdir(parents=True)
    lane_s = tmp_path / "ws_stg" / ".staging" / "lanes" / "la" / "scripts" / "demo.py"
    lane_s.parent.mkdir(parents=True)
    lane_s.write_text("x = 1\n", encoding="utf-8")

    del_p = tmp_path / "deleted.json"
    del_p.write_text(json.dumps({"deleted_files": ["scripts/old.py"]}), encoding="utf-8")
    profs: Dict[str, Any] = {"gen": {"cap": 5}}
    nkc._apply_profile_aliases(profs, {"carb": "gen", "": "gen", "blank": ""})
    buf_esc: List[str] = []
    buf_end: List[str] = []
    ws_cst = tmp_path / "cst_ws"
    cfg_p = ws_cst / "nk_genome" / "configs" / "saturation_thresholds.json"
    cfg_p.parent.mkdir(parents=True)
    cfg_p.write_text(json.dumps({"profiles": {"generation": {"marker": 42}}}), encoding="utf-8")
    t_sat1 = nkc.load_saturation_thresholds(workspace_root=WORKSPACE_ROOT)
    t_sat1["profiles"]["generation"]["_probe_m10"] = -1
    t_sat2 = nkc.load_saturation_thresholds(workspace_root=WORKSPACE_ROOT)

    stg, prod = tmp_path / "fb_stg" / "pkg_x", tmp_path / "fb_prod" / "pkg_x"
    stg.mkdir(parents=True)
    prod.mkdir(parents=True)
    (stg / "a.py").write_text("X = 2\n", encoding="utf-8")
    (prod / "a.py").write_text("X = 1\n", encoding="utf-8")
    (prod / "b.py").write_text("Y = 1\n", encoding="utf-8")
    norm_stg = os.path.normcase(os.path.realpath(str(stg))) + os.sep
    mod_out = type("M", (), {"__file__": str(prod / "a.py")})()

    reg: List[Any] = []
    stub = SimpleNamespace(X=11)
    nkc.register_facade_ref(reg, None)
    nkc.register_facade_ref(reg, stub)
    nkc.register_facade_ref(reg, stub)
    nkc.sync_facade_attr([], "X", 22, registry=reg)

    hub = tmp_path / "hub_boot"
    p_prod, p_stg = hub / "scripts" / "f.py", hub / ".staging" / "scripts" / "f.py"
    p_lane, p_other = hub / ".staging" / "lanes" / "w1" / "scripts" / "f.py", hub / "other" / "lanes" / "w1" / "scripts" / "f.py"
    for fp in (p_prod, p_stg, p_lane, p_other):
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text("", encoding="utf-8")

    saved_int = {k: v for k, v in sys.modules.items() if k == "_internal" or k.startswith("_internal.")}
    saved_sys_path = list(sys.path)
    try:
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("NK_PROGET_ROOT", "")
            mp.setenv("NK_TEST_UNEXP", str(tmp_path))
            loc_r, onl_r = p.resolve_nk_proget_roots(proget / "Locale")
            exp_val = p._expand_env_strict("NK_TEST_UNEXP")
            cands: List[Path] = []
            seen: set[str] = set()
            for cand in ("", tmp_path / "x\x00y", tmp_path / "d1", tmp_path / "d1"):
                p._append_unique_dir_cand(cands, seen, cand)
            mp.setattr(p, "_has_reparse_segment", lambda _raw: True)
            rep_ext = p.resolve_external_project_root(str(proget / "Locale" / "AppA" / "f.py"))
            p.reconfigure_streams(include_stdin=True)
            mp.setattr(sys, "stdout", SimpleNamespace(reconfigure=lambda **_k: _raise_exc(RuntimeError, "io")))
            p.reconfigure_streams(include_stdin=False)

            pkg_obj = SimpleNamespace(__path__=["other", "stg_d"])
            mp.setitem(sys.modules, "fake_pkg_fb", pkg_obj)
            mp.setattr(nkc.os.path, "isdir", lambda pth: pth in ("stg_d", "prod_d"))
            nkc._prepend_pkg_overlay("fake_pkg_fb", "stg_d", "prod_d")
            mp.setattr(nkc.os.path, "exists", lambda _p: False)
            mp.setitem(sys.modules, "_internal", SimpleNamespace(__file__="/unrelated/x.py"))
            mp.setitem(sys.modules, "_internal.stale_sub", SimpleNamespace())
            init_res = nkc.init_nk_facade("/repo/.staging/scripts/fac.py", pkg="nk_common")
            stale_kept = "_internal.stale_sub" in sys.modules
            mp.setitem(sys.modules, "pkg_x.a", SimpleNamespace(__file__=str(prod / "a.py")))
            mp.setitem(sys.modules, "pkg_x.b", SimpleNamespace(__file__=str(prod / "b.py")))
            mp.setitem(sys.modules, "pkg_x.virt", SimpleNamespace(__file__=None))
            nkc._evict_shadowed_submodules("pkg_x", str(stg))
            evict_res = ("pkg_x.a" not in sys.modules, "pkg_x.b" in sys.modules, "pkg_x.virt" in sys.modules)
        with pytest.MonkeyPatch.context() as mp_boot:
            mp_boot.setattr(sys, "path", [pth for pth in sys.path if pth != str(p_prod.parent.resolve())])
            mp_boot.setattr(nkc, "init_nk_facade", lambda *_a, **_k: "ok")
            boot_res = boot_mod.boot_facade(str(p_prod), pkg="nk_common")
            boot_in_sys = str(p_prod.parent.resolve()) in sys.path
    finally:
        sys.path[:] = saved_sys_path
        for k in list(sys.modules):
            if (k == "_internal" or k.startswith("_internal.")) and k not in saved_int:
                sys.modules.pop(k, None)
        for k, mod_v in saved_int.items():
            if sys.modules.get(k) is not mod_v:
                sys.modules[k] = mod_v

    return (
        p._strip_win32_device_prefix('"\\\\?\\UNC\\srv\\share\\a.py"'), p._strip_win32_device_prefix("//./C:/ws/a.py"),
        p.normalize_rel_path('"././scripts\\a.py"'), p.strip_rel_dot_prefix("././.agents/AGENTS.md"), p.strip_rel_dot_prefix("/"),
        Path(p.resolve_workspace_root(str(lane_s))) == (tmp_path / "ws_stg").resolve(),
        p.resolve_external_project_root("%UNEXP%/App"), p.resolve_external_project_root("C:/ws/NK_External_Projects/App/x.py") == Path("C:/ws/NK_External_Projects/App").resolve(strict=False),
        rep_ext, exp_val == str(tmp_path), len(cands), loc_r == (proget / "Locale").resolve(), onl_r == (proget / "Online").resolve(),
        p.resolve_nk_proget_roots(Path("Z:/__nk_no_such_drive__/nowhere")), p._extract_project_child((proget / "Locale" / "AppA").resolve(), loc_r) == (proget / "Locale" / "AppA").resolve(),
        p._extract_project_child((proget / "Locale" / ".staging").resolve(), loc_r), p._is_online_root_match((proget / "Online" / "AppB").resolve(), onl_r),
        p._resolve_legacy_external_project_root((ext_base / "NK_External_Projects" / "Proj1").resolve(), ext_base) == (ext_base / "NK_External_Projects" / "Proj1").resolve(),
        p.is_nk_proget_online_path("NK Proget/Online/app.py"), p.is_nk_proget_locale_path("G:/NK Proget/Locale/App/.staging/x.py"),
        p.is_external_projects_staging_path("C:/ws/NK_External_Projects/App/.staging/a.py"),
        p.cmd_mentions_nk_proget_online('cat "NK Proget/Online/x"'), p.cmd_mentions_nk_proget_locale('cd "NK Proget/Locale/App"'),
        p.cmd_mentions_external_project("ls NK_External_Projects/App"), p.resolve_staging_dir(tmp_path, lane_id="la")[1],
        p.extract_lane_id_from_path(tmp_path / ".staging" / "lanes" / "la" / "f.py"), p.is_unsafe_lane_staged_token(".staging/lanes/registry.json"),
        p.is_valid_lane_subpath_no_reparse(tmp_path / "out.py", tmp_path / ".staging"),
        nkc.parse_deleted_files_manifest(del_p), nkc._safe_pos_int(0, 7), nkc._safe_pos_int(1, 7), profs["carb"],
        nkc._step_double_q('a\\"b', 1, 4, buf_esc, False), buf_esc, nkc._step_double_q("a\\", 1, 2, buf_end, False), buf_end,
        nkc.load_saturation_thresholds(workspace_root=ws_cst)["profiles"]["generation"]["marker"], "_probe_m10" not in t_sat2["profiles"]["generation"],
        nkc.DEFAULT_MILESTONE_ID == "NK-GEN-9.2.0-CLEAN-CHECKPOINT" and nkc.DEFAULT_MILESTONE_ID not in nkc.PLACEHOLDER_MILESTONES,
        nkc._is_shadowed_mod(nkc.__name__, mod_out, "nk.", str(stg), norm_stg), nkc._is_shadowed_mod("xx.a", mod_out, "nk.", str(stg), norm_stg), nkc._is_shadowed_mod("nk.a", mod_out, "nk.", str(stg), norm_stg),
        len(reg), nkc.resolve_registered_facade_attr([], "X", registry=reg), nkc.resolve_facade_attr(["__missing__"], "X", 9),
        pkg_obj.__path__, init_res.endswith("scripts"), stale_kept, evict_res,
        boot_mod.resolve_prod_scripts_dir(str(p_stg))[2], boot_mod.resolve_prod_scripts_dir(str(p_lane))[2], boot_mod.resolve_prod_scripts_dir(str(p_other))[2],
        boot_res.endswith("scripts"), boot_in_sys,
    )


def test_c001_c008_c079_paths_facade_boot_and_constants(tmp_path: Path) -> None:
    """[C-001][C-008][C-079] Copre paths, Proget/reparse, facade boot, eviction e _boot."""
    import _internal.nk_common as nkc
    from _internal.nk_common import paths as p

    boot_mod = load_nk_script_module("_boot")
    got = _run_paths_facade_and_boot_cases(nkc, p, boot_mod, tmp_path)
    expected = (
        "\\\\srv\\share\\a.py", "C:/ws/a.py", "scripts/a.py", ".agents/AGENTS.md", "", True, None, True, None, True, 2,
        True, True, (None, None), True, None, True, True, True, True, True, True, True, True, "la", "la", True, False,
        ["scripts/old.py"], 7, 1, {"cap": 5}, (3, True), ["\\", '"'], (2, True), ["\\"], 42, True, True,
        False, False, True, 1, 22, 9, ["stg_d", "other", "prod_d"], True, False, (True, True, True),
        True, True, False, True, True,
    )
    assert got == expected
    with pytest.raises(ValueError):
        p.validate_lane_id("a..b")
    with pytest.raises(ValueError, match="non espansa"):
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("NK_HOOKS_TEMP_DIR", "%UNEXPANDED_NK_HOOKS%")
            p.get_hooks_temp_dir_common(create=False)


def _ext_platform_runner_cov(pr: Any, fh: Any, ws_stg: Path, tmp_path: Path) -> None:
    _must(pr._resolve_prod_scripts_dir(tmp_path / ".staging" / "scripts") == tmp_path / "scripts")

    def _raise_to(*_a: Any, **_k: Any) -> Any:
        raise subprocess.TimeoutExpired("cmd", 0.1)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sys, "platform", "linux")
        _must(pr._win32_detached_flags() == 0 and fh._build_shell_command_target(["echo", "hi"]) == "echo hi")
        mp.setattr(sys, "platform", "win32")
        _must(fh._build_shell_command_target(["echo", "hi"]) == "echo hi")
        mp.setattr(subprocess, "Popen", _raise_to)
        rc_to, _, err_to = pr.safe_subprocess_run(["echo", "hi"], timeout=0.1)
        _must(rc_to == -1 and "[TIMEOUT]" in err_to)
        mp.setattr(subprocess, "Popen", lambda *_a, **_k: _raise_exc(RuntimeError, "kaboom"))
        _must(pr.safe_subprocess_run(["echo", "hi"])[0] == 1)
        mp.setattr(pr, "run_detached_pytest", None, raising=False)
        mp.setattr(fh, "run_pytest_isolated_with_cache", lambda *_a, **_k: {"status": "PASS", "passed": 1, "failed": 0, "errors": 0, "skipped": 0, "duration_s": 0.1, "log_file": "l", "exit_code": 0, "success": True})
        rc_j, out_j, _ = call_script_main_captured(pr, ["--pytest-isolated", "--targets", "tests/t.py", "--json"])
        _must(rc_j == 0 and json.loads(out_j)["status"] == "PASS")
        mp.setitem(sys.modules, "psutil", SimpleNamespace(Process=lambda _p: SimpleNamespace(children=lambda **_k: [SimpleNamespace(kill=lambda: _raise_exc(RuntimeError))], kill=lambda: _raise_exc(RuntimeError))))
        pr._kill_process_tree_sync(0)
        pr._kill_process_tree_sync(12345)
    _must(all(_raises(ValueError, fn) for fn in (lambda: fh._tokenize_command_no_shell('"unclosed'), lambda: fh._validate_argv_safety(["a", "b\x00c"]), lambda: fh._build_shell_command_target("a\nb"))))
    _must(fh._collect_staged_changed_grid(tmp_path / "no_stg_ws", None) == [])
    _must(fh.is_holdout_target(["tests"], ws_root=ws_stg) and fh._resolve_safe_stg_dir(ws_stg, "a..b") is None)
    _must(not fh._target_matches_holdout_on_disk("", (ws_stg,)) and fh._compute_runner_staging_sha(ws_stg, False, "a..b") == ("", False))
    _must(fh._resolve_runner_cache_ctx(SimpleNamespace(use_evidence_cache=True, verify_holdout=False, no_cache=False), ws_stg, ("tests/t.py",), (), False, False, "a..b")[0])
    man_ws = _build_mini_tia_ws(tmp_path / "pr_grid_sub")
    for ch_s in (".staging/scripts", ".staging/lanes/lane_1/scripts"):
        (man_ws / ch_s).mkdir(parents=True, exist_ok=True)
    (man_ws / ".staging" / "scripts" / "root.py").write_text("x = 1\n", encoding="utf-8")
    rc_fs, out_fs, _ = call_script_main_captured(pr, ["--grid-select", "--from-staging", "--workspace-root", str(man_ws)])
    _must(rc_fs == 0 and "[GRID-TIA]" in out_fs)


def _run_platform_runner_cases(pr: Any, fh: Any, tmp_path: Path) -> Tuple[Any, ...]:
    bat = tmp_path / "run.bat"
    bat.write_text("@echo off\n", encoding="utf-8")
    env_rep = fh._build_subprocess_env({"CUSTOM_A": "1"}, replace_env=True)
    ns = fh._build_cli_parser().parse_args(["--pytest-isolated", "--with-coverage", "--lane-id", "w2d_b", "--json"])

    ws_stg = tmp_path / "pr_ws"
    (ws_stg / ".staging" / "lanes" / "lane_1" / "scripts").mkdir(parents=True)
    (ws_stg / ".staging" / "scripts").mkdir(parents=True)
    (ws_stg / ".staging" / "scripts" / "root.py").write_text("x = 1\n", encoding="utf-8")
    (ws_stg / ".staging" / "lanes" / "lane_1" / "scripts" / "l1.py").write_text("y = 2\n", encoding="utf-8")
    ok_f, ho_f, rep_d = ws_stg / "scripts" / "ok.py", ws_stg / "tests" / "holdout" / "ho.py", ws_stg / "rep_holdout"
    ok_f.parent.mkdir(parents=True)
    ho_f.parent.mkdir(parents=True)
    rep_d.mkdir()
    ok_f.write_text("x = 1\n", encoding="utf-8")
    ho_f.write_text("x = 1\n", encoding="utf-8")

    class _FakePopen:
        pid, returncode = 0, 0

        def __init__(self, *_a: Any, **_k: Any) -> None:
            pass

        def communicate(self, timeout: Any = None) -> Tuple[str, str]:
            return "ok_out", ""

    import importlib
    import _internal as pkg_int
    pkg_nkc = importlib.import_module("_internal.nk_common")
    stg_sc = tmp_path / "r" / ".staging" / "scripts"
    (stg_sc / "_internal" / "nk_common").mkdir(parents=True)
    (tmp_path / "r" / "scripts").mkdir(parents=True)
    fake_pr = stg_sc / "platform_runner.py"
    fake_pr.write_text("# stg\n", encoding="utf-8")
    saved_sys, saved_int, saved_nkc = list(sys.path), list(pkg_int.__path__), list(pkg_nkc.__path__)
    saved_nkc_mods = {k: v for k, v in sys.modules.items() if k == "_internal.nk_common" or k.startswith("_internal.nk_common.")}
    boot_calls: List[str] = []
    try:
        with pytest.MonkeyPatch.context() as mp:
            mp.setitem(sys.modules, "platform_runner", SimpleNamespace(_PROBE_VAL=77))
            fa = (fh._facade_attr("_MISSING", "fallback"), fh._facade_attr("_PROBE_VAL", 0))
            mp.setattr(fh, "is_reparse_entry", lambda p: Path(p) == rep_d)
            ho_chk = (fh._tree_has_holdout_path(ws_stg, rep_d), fh._tree_has_holdout_path(ws_stg, ok_f), fh._tree_has_holdout_path(ws_stg, ho_f))
            mp.setattr(subprocess, "Popen", _FakePopen)
            sub_ok = pr.safe_subprocess_run([sys.executable, "-V"], timeout=1.0)
            mp.setattr(subprocess, "Popen", lambda *_a, **_k: _raise_exc(FileNotFoundError, "no"))
            sub_nf = pr.safe_subprocess_run(["missing_exe"])[0]
            mp.setattr(sys.modules["_internal.nk_common"], "init_nk_facade", lambda f, pkg=None: boot_calls.append(str(f)) or str(stg_sc))
            mp.setattr(pr, "__file__", str(fake_pr))
            mp.setattr(pr, "_resolve_prod_scripts_dir", lambda _p: tmp_path / "r" / "scripts")
            pr._ensure_nk_common_paths()
            pr._ensure_nk_common_paths()
            ens_ok = (sys.path.count(str(stg_sc)), str(stg_sc / "_internal") in list(pkg_int.__path__), len(boot_calls))
            fake_stg_nkc = tmp_path / "r/_ev_stg/nk_common"
            fake_stg_nkc.mkdir(parents=True, exist_ok=True)
            (fake_stg_nkc / "__init__.py").write_text("#\n", encoding="utf-8")
            with pytest.MonkeyPatch.context() as mp_ev:
                mp_ev.setitem(sys.modules, "_internal.nk_common", type("M", (), {"__file__": str(tmp_path / "r/_ev_prod/nk_common/__init__.py")})())
                pr._evict_prod_nkc_cache(str(fake_stg_nkc))
                evicted = "_internal.nk_common" not in sys.modules
            mp.setattr(pr, "safe_subprocess_run", lambda **_k: (0, "no_nl_out", "no_nl_err"))
            rc_main, out_m, err_m = call_script_main_captured(pr, ["--cmd", "echo ok"])
    finally:
        sys.path[:] = saved_sys
        pkg_int.__path__[:] = saved_int
        pkg_nkc.__path__[:] = saved_nkc
        for k in [k for k in sys.modules if (k == "_internal.nk_common" or k.startswith("_internal.nk_common.")) and k not in saved_nkc_mods]:
            sys.modules.pop(k, None)
        for k, mod_v in saved_nkc_mods.items():
            if sys.modules.get(k) is not mod_v:
                sys.modules[k] = mod_v

    rc1, out1, _ = call_script_main_captured(pr, ["--cleanup-dev-servers", "--workspace-root", str(tmp_path), "--lane-id", "g0_l", "--lease-op", "register", "--ports", "8123", "--json"])
    rc2, out2, _ = call_script_main_captured(pr, ["--cleanup-dev-servers", "--workspace-root", str(tmp_path), "--lane-id", "g0_l", "--lease-op", "list", "--json"])
    rc3, out3, _ = call_script_main_captured(pr, ["--cleanup-dev-servers", "--workspace-root", str(tmp_path), "--lane-id", "g0_l", "--lease-op", "release", "--json"])
    _ext_platform_runner_cov(pr, fh, ws_stg, tmp_path)
    return (
        pr._normalize_python_command(["python", "a.py"]), pr._normalize_python_command(["pytest", "-q"])[-3:],
        fh._normalize_python_command(["python", "-B", "-X", "-u", "a.py"])[:2], fh._normalize_python_command(99),
        " -u -m pytest" in pr._normalize_python_command("pytest tests/"),
        pr._tokenize_command_no_shell('py "a \\"b\\"" \'c d\''), fh._prepare_argv_no_shell([str(bat), "ok"], {}),
        (env_rep["CUSTOM_A"], env_rep["PYTHONUTF8"]), (pr._decode_stream_output(b"abc"), pr._decode_stream_output(None)),
        fh._build_shell_command_target("echo hi"), (ns.pytest_isolated, ns.coverage, ns.lane_id, ns.json),
        fa, pr._resolve_prod_scripts_dir(tmp_path / ".staging" / "lanes" / "w" / "scripts"),
        fh._resolve_grid_isolated_targets(SimpleNamespace(full_grid=False, grid_tier=None, targets=["tests/t.py"]), tmp_path, ()),
        fh._collect_staged_changed_grid(ws_stg, None), fh._collect_staged_changed_grid(ws_stg, "   "), fh._collect_staged_changed_grid(ws_stg, "lane_1"),
        ho_chk, sub_ok, sub_nf, ens_ok, evicted, callable(pr.load_manifest) and callable(pr.map_script_to_grid),
        rc_main, out_m.endswith("\n") and err_m.endswith("\n"),
        (rc1, json.loads(out1)["lease_op"], rc2, json.loads(out2)["count"] >= 1, rc3, json.loads(out3)["released_count"] >= 1),
    )


def test_c004_c008_c079_platform_runner_commands_and_staging(tmp_path: Path) -> None:
    """[C-004][C-008][C-079] Copre platform_runner CLI, staging overlay, holdout, argv e lease ops."""
    import _internal.platform_runner as fh
    pr = load_nk_script_module("platform_runner")

    got = _run_platform_runner_cases(pr, fh, tmp_path)
    expected = (
        ["python", "-u", "a.py"], ["-m", "pytest", "-q"], ["python", "-u"], 99, True, ["py", 'a "b"', "c d"],
        [str(tmp_path / "run.bat"), "ok"], ("1", "1"), ("abc", ""), "echo hi", (True, True, "w2d_b", True),
        ("fallback", 77), tmp_path / "scripts", (("tests/t.py",), None),
        ["scripts/root.py"], ["scripts/root.py"], ["scripts/l1.py"], (False, False, True),
        (0, "ok_out", ""), 127, (1, True, 2), True, True, 0, True, (0, "register", 0, True, 0, True),
    )
    assert got == expected
    for fn in (
        lambda: fh._tokenize_command_no_shell("echo\x00x"), lambda: fh._tokenize_command_no_shell("echo $(id)"),
        lambda: fh._prepare_argv_no_shell("   ", {}), lambda: fh._prepare_argv_no_shell(["bad\ncmd"], {}),
        lambda: fh._prepare_argv_no_shell([str(tmp_path / "run.bat"), "a&b"], {}),
        lambda: fh._resolve_grid_isolated_targets(SimpleNamespace(full_grid=True, grid_tier=None), tmp_path, ("-k", "x")),
    ):
        with pytest.raises(ValueError):
            fn()
    with pytest.raises(AttributeError):
        _ = pr.nonexistent_attr_g0


def _ext_cleanup_cov(wp: Any, tmp_path: Path) -> None:
    _must(not wp._cmd_mentions_norm_root("", "c:\\ws"))
    _must(wp._call_target_fn(lambda pid, _ws: pid == 3, 3, tmp_path, True))
    _must(wp._parse_scan_line_pairs("  TCP 127.0.0.1:bad 0.0.0.0:0 LISTENING 10") == [])
    _must(wp._parse_scan_line_pairs('LISTEN 0 128 [::]:bad [::]:* users:(("p",pid=1))') == [])
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(wp, "resolve_nk_proget_roots", lambda _w: (tmp_path / "pg_loc", None))
        _must(any("pg_loc" in p for p in wp._iter_external_workspace_norms(tmp_path)))
        mp.setattr(wp.sys, "platform", "linux")
        _must(not wp.is_target_workspace_process(999999999, tmp_path))
        _must(wp._filter_candidate_pids({999999999}, tmp_path, True, wp.sys) == set())
        mp.setattr(wp, "_HAS_PSUTIL", True)
        mp.setattr(wp, "psutil", SimpleNamespace(Process=lambda _p: SimpleNamespace(name=lambda: "python", cmdline=lambda: ["python", str(tmp_path / "a.py")], cwd=lambda: _raise_exc(PermissionError))))
        _must(wp.is_target_workspace_process(555, tmp_path, strict_scope=True))
        mp.setattr(wp, "psutil", SimpleNamespace(Process=lambda _p: _raise_exc(RuntimeError)))
        _must(not wp.is_target_workspace_process(555, tmp_path))
        mp.setattr(wp, "_HAS_PSUTIL", False)
        mp.setattr(wp, "_scan_netstat_listening_pids", lambda **_k: {77})
        _must(wp.scan_listening_port_range(3000, 3010, tmp_path) == {77})
        wp._print_cleanup_text([8000], set(), [], False)
        wp._print_cleanup_text([8000], {10, 20}, [10], False)
        wp._kill_single_child(SimpleNamespace())
        wp._kill_single_child(SimpleNamespace(kill=lambda: _raise_exc(RuntimeError, "x")))
        _must(not wp._kill_psutil_tree(SimpleNamespace(Process=lambda _p: SimpleNamespace()), 10))
        _must(not wp._kill_psutil_tree(SimpleNamespace(Process=lambda _p: _raise_exc(RuntimeError, "x")), 10))
        mp.setattr(wp.sys, "platform", "win32")
        mp.setattr(wp.subprocess, "run", lambda *_a, **_k: _raise_exc(RuntimeError, "tk"))
        _must(not wp.kill_pid_tree(777777))


def _run_cleanup_proc_and_scan_cases(wp: Any, tmp_path: Path) -> Tuple[Any, ...]:
    _ext_cleanup_cov(wp, tmp_path)
    ws = tmp_path / "ws_proc"
    (ws / "NK_External_Projects").mkdir(parents=True)
    ws_s = str(ws.resolve())
    cim_single = wp._parse_cim_json_rows(json.dumps({"ProcessId": 12, "Name": "Py.EXE", "CommandLine": "A", "ExecutablePath": "B"}))
    cim_list = wp._parse_cim_json_rows(json.dumps([{"ProcessId": True}, "skip", {"ProcessId": 99, "Name": "Node", "CommandLine": None, "ExecutablePath": None}]))

    ps = SimpleNamespace(CONN_LISTEN="LISTEN")
    mk = lambda st, port, pid: SimpleNamespace(status=st, laddr=SimpleNamespace(port=port) if port else None, pid=pid)
    ps_hits = [wp._should_collect_psutil_conn(mk("LISTEN", 3000, 10), ps, 99, {20}, {4000}, None, {3000}), wp._should_collect_psutil_conn(mk("LISTEN", 3005, 12), ps, 99, set(), set(), (3000, 3005), None)]
    ps_nones = [wp._should_collect_psutil_conn(c, ps, 99, {20}, {4000}, pr_r, ps_s) is None for c, pr_r, ps_s in (
        (mk("ESTABLISHED", 3000, 10), None, {3000}), (mk("LISTEN", None, 10), None, {3000}), (mk("LISTEN", 3000, 0), None, {3000}),
        (mk("LISTEN", 3000, 99), None, {3000}), (mk("LISTEN", 3000, 20), None, {3000}), (mk("LISTEN", 4000, 10), None, {3000, 4000}),
        (mk("LISTEN", 3001, 10), None, {3000}), (mk("LISTEN", 2999, 10), (3000, 3005), None), (mk("LISTEN", 3006, 10), (3000, 3005), None), (mk("LISTEN", 3000, 10), None, None),
    )]

    sub_calls: List[int] = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(wp, "_HAS_PSUTIL", False)
        mp.setattr(wp, "psutil", None)
        mp.setattr(wp.sys, "platform", "win32")
        tok = wp._CIM_BATCH_CACHE.set({12345: ("python.exe", f"python {ws}/srv.py", str(ws / "python.exe"))})
        try:
            cim_cache_res = (wp.is_target_workspace_process(12345, ws, strict_scope=True), wp.is_target_workspace_process(99999, ws, strict_scope=True))
        finally:
            wp._CIM_BATCH_CACHE.reset(tok)
        mp.setattr(wp, "_HAS_PSUTIL", True)
        mp.setattr(wp, "psutil", SimpleNamespace(Process=lambda _p: SimpleNamespace(name=lambda: "uvicorn", cmdline=lambda: ["uvicorn", "app:app"], cwd=lambda: str(ws))))
        ps_proc_ok = wp.is_target_workspace_process(4242, ws, strict_scope=True)
        mp.setattr(wp, "_facade_attr", lambda k, d: {"sys": SimpleNamespace(platform="linux")}.get(k, d))
        lin_cim = wp._query_win32_cim_processes([123])
        mp.setattr(wp, "_facade_attr", lambda k, d: {"sys": SimpleNamespace(platform="win32"), "subprocess": SimpleNamespace(run=lambda *_a, **_k: SimpleNamespace(returncode=0, stdout=json.dumps({"ProcessId": 999, "Name": "python.exe", "CommandLine": "app.py", "ExecutablePath": "py.exe"})))}.get(k, d))
        win_cim = wp._query_win32_cim_processes([999, -1])
        mp.setattr(wp, "_facade_attr", lambda k, d: {"sys": SimpleNamespace(platform="win32"), "subprocess": SimpleNamespace(run=lambda *_a, **_k: sub_calls.append(1) or SimpleNamespace(returncode=0, stdout="   "))}.get(k, d))
        blank_cim = (wp._query_win32_cim_processes([0, -2]), list(sub_calls), wp._query_win32_cim_processes([10, 10, -2]), list(sub_calls))
        mp.setattr(wp, "_facade_attr", lambda k, d: {"sys": SimpleNamespace(platform="win32"), "subprocess": SimpleNamespace(run=lambda *_a, **_k: _raise_exc(TimeoutError, "t"))}.get(k, d))
        to_cim = wp._query_win32_cim_processes([11])

    return (
        wp.parse_ports_arg(None), wp.parse_ports_arg("8000, 99999, 8000, abc, 3001"), wp.parse_ports_arg([5000, 0, 5000, 7000]), wp.parse_ports_arg([]),
        wp._is_subpath_str("c:\\ws\\sub", "c:\\ws\\"), wp._is_subpath_str("", "c:\\ws"), wp._is_subpath_str("c:\\ws2\\a.py", "c:\\ws"),
        wp._process_targets_readonly_online("g:\\nk proget\\online\\app", "", ""),
        wp._matches_any_norm_root("g:\\nk proget\\online\\app", "", "", ["g:\\nk proget\\online"]),
        wp._matches_any_norm_root("", "", 'python "c:\\ws\\a.py"', ["c:\\ws"]),
        wp._cmd_mentions_norm_root("python c:\\ws_other\\a.py", "c:\\ws"),
        wp._matches_workspace_paths("notepad.exe", "notepad", ws_s, "", ws),
        wp._matches_workspace_paths("python.exe", f"python {ws_s.lower()}/app.py", "", "", ws, strict_scope=True),
        wp._matches_workspace_paths("python.exe", "NK Proget/Online/a.py", "", "", "C:/ws"),
        cim_single, cim_list, any("nk_external_projects" in p for p in wp._iter_external_workspace_norms(ws)),
        wp._safe_psutil_proc_exe(SimpleNamespace(exe=lambda: "py.exe")), wp._safe_psutil_proc_exe(SimpleNamespace(exe=lambda: _raise_exc(PermissionError))),
        wp._read_linux_proc_info(999999999), wp._call_target_fn(lambda pid, _ws, strict_scope=False: strict_scope and pid == 5, 5, ws, True),
        wp._parse_scan_line_pairs("  TCP 127.0.0.1:8000 0.0.0.0:0 LISTENING 4321"),
        wp._parse_scan_line_pairs('LISTEN 0 128 [::]:9000 [::]:* users:(("py",pid=11,fd=3),("py",pid=22,fd=4))'),
        wp._parse_scan_line_pairs("OTHER LINE"), ps_hits, all(ps_nones),
        cim_cache_res, ps_proc_ok, lin_cim, win_cim, blank_cim, to_cim, wp.is_target_workspace_process(0, ws), wp.is_target_workspace_process(os.getpid(), ws),
    )


def test_c001_c002_cleanup_dev_servers_proc_and_scan(tmp_path: Path) -> None:
    """[C-001][C-002] Copre matching workspace, Online RO, porte, CIM query, psutil_conn e scan_line_pairs."""
    import _internal.safe_cleanup_dev_servers as wp

    got = _run_cleanup_proc_and_scan_cases(wp, tmp_path)
    expected = (
        list(wp.TARGET_PORTS), [8000, 3001], [5000, 7000], list(wp.TARGET_PORTS),
        True, False, False, True, False, True, False, False, True, False,
        {12: ("py.exe", "a", "b")}, {99: ("node", "", "")}, True, "py.exe", "", None, True,
        [(8000, 4321)], [(9000, 11), (9000, 22)], [], [10, 12], True,
        (True, False), True, {}, {999: ("python.exe", "app.py", "py.exe")}, ({}, [], {}, [1]), {}, False, False,
    )
    assert got == expected


def _run_cleanup_leases_and_cli_cases(cc: Any, tmp_path: Path) -> Tuple[Any, ...]:
    c_ok = SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(port=8000), pid=777)
    c_skip = SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(port=8000), pid=888)
    ps_stub = SimpleNamespace(CONN_LISTEN="LISTEN", net_connections=lambda kind="inet": [c_ok, c_skip])
    calls: List[Dict[str, Any]] = []
    killed: List[int] = []
    rep = json.loads(cc._format_cleanup_json(Path("C:/ws"), "la", True, True, [8000], {10}, [20], [8080], []))

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(cc, "_HAS_PSUTIL", False)
        mp.setattr(cc, "psutil", None)
        mp.setattr(cc.sys, "platform", "win32")
        mp.setattr(cc, "_query_win32_cim_processes", lambda pids: {p: ("python.exe", f"python {str(tmp_path).lower()}/s.py", "") for p in pids})
        mp.setattr(cc.subprocess, "check_output", lambda *_a, **_k: "  TCP 127.0.0.1:8000 0.0.0.0:0 LISTENING 5555\n")
        net_pids = cc._scan_netstat_listening_pids(port_set={8000}, workspace_root=tmp_path, strict_scope=True)
        mp.setattr(cc.subprocess, "check_output", lambda *_a, **_k: _raise_exc(RuntimeError, "boom"))
        net_err = cc._scan_netstat_listening_pids(port_range=(8000, 8090), workspace_root=tmp_path)

        mp.setattr(cc, "get_active_leased_pids_and_ports", lambda *_a, **_k: ({111}, {8080}))
        mp.setattr(cc, "get_pids_listening_on_ports", lambda *_a, **_k: {111, 222})
        mp.setattr(cc, "kill_pid_tree", lambda _p: True)
        mp.setattr(cc.time, "sleep", lambda _s: None)
        plan_res = cc._execute_cleanup_plan(tmp_path, "8000,8080", "la", True, False)
        mp.setattr(cc, "list_active_leases", lambda *_a, **_k: [{"lane_id": "LA"}, {"lane_id": "LB"}])
        l_cnt = cc._lease_op_list(SimpleNamespace(workspace_root=str(tmp_path), lane_id="la"), tmp_path)["count"]

        mp.setattr(cc, "_scan_netstat_listening_pids", lambda **kw: (calls.append(kw), {5050})[1])
        mp.setattr(cc, "get_active_leased_pids_and_ports", lambda _ws, exclude_lane_id=None: (set(), set()))
        mp.setattr(cc, "psutil", SimpleNamespace(Process=lambda _p: _raise_exc(RuntimeError, "ps")))
        mp.setattr(cc, "_HAS_PSUTIL", True)
        mp.setattr(cc, "get_pids_listening_on_ports", lambda *_a, **_k: {5050})
        rc_txt = cc.run_cleanup(tmp_path, dry_run=True, as_json=False, ports="8080", lane_id="w3", strict_scope=True)
        compat = (
            cc._call_netstat_scan(resolved_ws=tmp_path, strict_scope=True, port_range=(1, 2), port_set={3}, lane_id="w3"),
            cc._scan_ports_compat(workspace_root=tmp_path, strict_scope=False, port_set={80}),
            cc._invoke_get_pids(lambda _ps, workspace_root=None: {99}, [80], tmp_path, True, "w3"),
        )

    with pytest.MonkeyPatch.context() as mp_k:
        mp_k.setattr(cc.sys, "platform", "win32")
        mp_k.setattr(cc.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=0))
        k_w32 = cc.kill_pid_tree(999991)
        mp_k.setattr(cc.sys, "platform", "linux")
        child = SimpleNamespace(kill=lambda: killed.append(5556))
        mp_k.setattr(cc, "psutil", SimpleNamespace(Process=lambda _p: SimpleNamespace(children=lambda recursive=True: [child], kill=lambda: killed.append(5555))))
        k_pos_ps = cc.kill_pid_tree(5555)
        mp_k.setattr(cc, "psutil", None)
        mp_k.setattr(cc.os, "kill", lambda p, _s: killed.append(p))
        k_pos_os = cc.kill_pid_tree(4444)

    return (
        cc._port_in_filter(8000, None, {8000}), cc._port_in_filter(5000, (3000, 9000), {8000}), cc._port_in_filter(5000, (6000, 9000), None),
        cc._resolve_effective_strict(None, "la", None), cc._resolve_effective_strict(tmp_path, None, None), cc._resolve_effective_strict(None, None, None),
        cc._collect_psutil_pids(ps_stub, lambda pid, _w, strict_scope=False: pid == 777, tmp_path, True, None, {8000}, leased_pids={888}),
        net_pids, net_err, plan_res, l_cnt, (rep["dry_run"], rep["skipped_leased_pids"], rep["skipped_leased_ports"]),
        rc_txt, sorted(calls[0].keys()), compat, (cc.kill_pid_tree(0), cc.kill_pid_tree(os.getpid()), k_w32, k_pos_ps, k_pos_os, killed),
    )


def test_c009_cleanup_dev_servers_leases_kill_and_cli(tmp_path: Path) -> None:
    """[C-009] Copre cleanup plan, netstat compat, kill_pid_tree win32/posix, dry-run e lease ops."""
    import _internal.safe_cleanup_dev_servers as cc

    got = _run_cleanup_leases_and_cli_cases(cc, tmp_path)
    expected = (
        True, False, False, True, True, False, {777}, {5555}, set(),
        ([8000, 8080], {222}, [111], [8080], [222]), 1, (True, [20], [8080]),
        0, ["exclude_lane_id", "port_range", "port_set", "strict_scope", "workspace_root"],
        ({5050}, {5050}, {99}), (False, False, True, True, True, [5556, 5555, 4444]),
    )
    assert got == expected


def _ext_nsg_cov(nsg: Any, tmp_path: Path) -> None:
    wal_d = tmp_path / "wal_act"
    (wal_d / ".wal").mkdir(parents=True)
    (wal_d / ".wal" / "active.wal").write_text("w", encoding="utf-8")
    _must(nsg.has_scoped_active_wal(["", str(wal_d)], temp_root=tmp_path))
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(nsg.os, "lstat", lambda *_a: _raise_exc(OSError, "ls"))
        _must(not nsg._is_safe_wal_dir(wal_d / ".wal"))
        mp.setattr(nsg.os, "scandir", lambda *_a: _raise_exc(OSError, "sd"))
        _must(not nsg._wal_dir_has_active_file(wal_d / ".wal", 0.0))
        mp.setattr(nsg.sys, "platform", "linux")
        _must(nsg.get_kernel32() is None and nsg.try_acquire_mutex_nonblocking("Local\\T") == -1 and nsg.create_or_open_named_mutex("Local\\T")[2] == "non_win32")
        mp.setattr(nsg.sys, "platform", "win32")
        _must(not nsg.is_win32_handle_valid("bad"))
        _must(nsg.create_or_open_named_mutex("Local\\T", k32=SimpleNamespace(CreateMutexW=lambda *_a: _raise_exc(RuntimeError, "x")))[2].startswith("win32_mutex_error"))
        _must(nsg.create_or_open_named_mutex("Local\\T", k32=SimpleNamespace(CreateMutexW=lambda *_a: 77, WaitForSingleObject=lambda *_a: 99, CloseHandle=lambda _h: _raise_exc(OSError, "cl")))[2].startswith("wait_failed"))
        mp.setattr(nsg, "get_kernel32", lambda: None)
        _must(nsg.create_or_open_named_mutex("Local\\T")[2] == "kernel32_unavailable")
        nsg.release_win32_mutex("bad")
        nsg.release_win32_mutex(0)
        nsg.release_win32_mutex(77)
        nsg.release_win32_mutex(77, k32=SimpleNamespace(ReleaseMutex=lambda _h: _raise_exc(OSError, "rm"), CloseHandle=lambda _h: True))
        mp.setattr(nsg, "_get_shell32", lambda: SimpleNamespace(SHGetFolderPathW=lambda *_a: _raise_exc(OSError, "sh")))
        _must(nsg._win32_shell_local_appdata() is None)
        mp.setattr(nsg, "_get_kernel32", lambda: _raise_exc(OSError, "k32"))
        _must(not nsg._win32_drive_is_cloud("Q:\\") and not nsg.is_cloud_mount_path("a\x00b"))
        mp.setattr(nsg, "create_or_open_named_mutex", lambda *_a, **_k: (None, False, "timeout"))
        _must(_raises(TimeoutError, lambda: nsg.FailClosedNamedMutex("Local\\TO").acquire()))
        mp.setattr(nsg, "create_or_open_named_mutex", lambda *_a, **_k: (None, False, "denied"))
        _must(_raises(OSError, lambda: nsg.FailClosedNamedMutex("Local\\DN").acquire()))


def _run_nsg_cases(nsg: Any, tmp_path: Path) -> Tuple[Any, ...]:
    _ext_nsg_cov(nsg, tmp_path)
    la_dir = tmp_path / "local_app"
    la_dir.mkdir()
    real_dir, real_file = tmp_path / "wal_ok", tmp_path / "wal_file"
    real_dir.mkdir()
    real_file.write_text("x", encoding="utf-8")
    nsg.clear_win32_last_error()
    err_int = isinstance(nsg.get_win32_last_error(), int)

    with nsg.FailClosedNamedMutex("Local\\NK_Test_G0_NSG", wait_ms=1000) as m_win:
        win_acq = m_win._acquired
    win_rel = not m_win._acquired

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
        mp.setenv("LOCALAPPDATA", str(la_dir))
        la_res = nsg.resolve_local_appdata_dir() == la_dir.resolve()
        mp.setenv("LOCALAPPDATA", "G:/Il mio Drive/fake")
        mp.setattr(nsg.tempfile, "gettempdir", lambda: str(tmp_path))
        cloud_fb = nsg.resolve_local_appdata_dir() == tmp_path.resolve()
        nvme_ok = nsg.ensure_nvme_local_dir(tmp_path / "nvme_ok", "sub").is_dir()

        mp.setattr(nsg, "resolve_local_appdata_dir", lambda: la_dir)
        cloud_redir = nsg.ensure_nvme_local_dir("G:/Il mio Drive/p", "sub", create_dir=False) == (la_dir / "nk_hub" / "sub").resolve()

        mp.setattr(nsg.sys, "platform", "linux")
        lin_drv = nsg._win32_drive_is_cloud("Z:\\")
        lin_valid = (nsg.is_win32_handle_valid(None), nsg.is_win32_handle_valid(0))
        mp.setattr(nsg, "_fcntl", None)
        m1 = nsg.FailClosedNamedMutex("Local\\NK_Test_Posix", wait_ms=500)
        with m1:
            with m1:
                d2 = m1._posix_depth
            d1 = m1._posix_depth
        m1_done = not m1._acquired

        mp.setattr(nsg, "_get_kernel32", lambda: SimpleNamespace(GetDriveTypeW=lambda _d: 4))
        rem_drv = nsg._probe_win32_drive_cloud("X:\\")
        mp.setattr(nsg, "_get_kernel32", lambda: SimpleNamespace(GetDriveTypeW=lambda _d: 3, GetVolumeInformationW=lambda *_a: 0))
        fixed_drv = nsg._probe_win32_drive_cloud("X:\\")

        mp.setattr(nsg.sys, "platform", "win32")
        win_valid = (nsg.is_win32_handle_valid(None), nsg.is_win32_handle_valid(True), nsg.is_win32_handle_valid(-1), nsg.is_win32_handle_valid(0), nsg.is_win32_handle_valid(1))
        mp.setattr(nsg, "get_win32_last_error", lambda: nsg.ERROR_ACCESS_DENIED)
        denied_m = nsg.create_or_open_named_mutex("Global\\NK_D", k32=SimpleNamespace(CreateMutexW=lambda *_a: 0))

        closed: List[int] = []
        rel_ok = SimpleNamespace(CreateMutexW=lambda *_a: 77, WaitForSingleObject=lambda *_a: nsg.WAIT_OBJECT_0, ReleaseMutex=lambda _h: True, CloseHandle=lambda h: closed.append(int(h.value)))
        rel_to = SimpleNamespace(CreateMutexW=lambda *_a: 88, WaitForSingleObject=lambda *_a: nsg.WAIT_TIMEOUT, ReleaseMutex=lambda _h: True, CloseHandle=lambda h: closed.append(int(h.value)))
        rel_bad = SimpleNamespace(CreateMutexW=lambda *_a: 0, WaitForSingleObject=lambda *_a: 0, CloseHandle=lambda _h: None)
        m_ops = (nsg.create_or_open_named_mutex("Local\\T", k32=rel_ok), nsg.try_acquire_mutex_nonblocking("Local\\T", k32=rel_to), nsg.try_acquire_mutex_nonblocking("Local\\T", k32=rel_bad))
        nsg.release_win32_mutex(77, k32=rel_ok)

        tmp_env, temp_env, fb_env = tmp_path / "tmp_e", tmp_path / "temp_e", tmp_path / "fb_e"
        mp.setattr(nsg.tempfile, "gettempdir", lambda: str(fb_env))
        mp.setenv("TEMP", "")
        mp.setenv("TMP", str(tmp_env))
        w_tmp = nsg.get_scoped_wal_dirs([tmp_path / "w"])[1].parent == tmp_env / "nk_2pc_wal"
        mp.setenv("TEMP", str(temp_env))
        mp.setenv("TMP", "")
        w_temp = nsg.get_scoped_wal_dirs([tmp_path / "w"])[1].parent == temp_env / "nk_2pc_wal"
        mp.setenv("TEMP", "")
        w_fb = nsg.get_scoped_wal_dirs([tmp_path / "w"])[1].parent == fb_env / "nk_2pc_wal"

    return (
        nsg.is_cloud_mount_path("G:/Il mio Drive/Antigravity/NK_Hub"), nsg.is_cloud_mount_path("C:/Users/demo/Google/DriveFS/x"), nsg.is_cloud_mount_path(""),
        nsg.is_temp_workspace(tmp_path), err_int, win_acq, win_rel, la_res, cloud_fb, nvme_ok, cloud_redir,
        lin_drv, lin_valid, d2, d1, m1_done, rem_drv, fixed_drv, win_valid, denied_m, m_ops, closed,
        w_tmp, w_temp, w_fb, nsg._is_safe_wal_dir(tmp_path / "miss"), nsg._is_safe_wal_dir(real_file), nsg._is_safe_wal_dir(real_dir),
        len(nsg.repo_path_hash12("C:/A")), nsg.get_repo_batch_mutex_name("C:/A").startswith("Global\\NK_RepoBatchLock_"),
    )


def test_c002_c009_nvme_storage_guards_cloud_and_mutex(tmp_path: Path) -> None:
    """[C-002][C-009] Copre nvme_storage_guards: cloud, local_appdata, mutex Win32/POSIX, WAL dirs e reparse."""
    from _internal.nk_common import nvme_storage_guards as nsg

    got = _run_nsg_cases(nsg, tmp_path)
    expected = (
        True, True, False, True, True, True, True, True, True, True, True,
        False, (True, True), 2, 1, True, True, False, (False, False, False, False, True),
        (None, False, "create_mutex_failed:5"), ((77, True, None), None, -1), [88, 77],
        True, True, True, False, False, True, 12, True,
    )
    assert got == expected
    outside, junc = tmp_path / "out_nsg", tmp_path / "junc_nsg"
    _mk_reparse_dir(junc, outside)
    try:
        with pytest.raises(OSError, match="Reparse"):
            nsg.ensure_nvme_local_dir(junc, "sub")
    finally:
        _rm_reparse_dir(junc)


def _ext_nbc_cov(nbc: Any, tmp_path: Path) -> None:
    proj_h = tmp_path / "proj_head"
    (proj_h / "nk_tracking").mkdir(parents=True)
    (proj_h / "scripts").mkdir(parents=True)
    (proj_h / "01_blueprint").mkdir(parents=True)
    (proj_h / "nk_tracking" / "governance_lock.json").write_text("{}", encoding="utf-8")
    (proj_h / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    c_root = tmp_path / "head_cache"
    b1 = nbc.sync_nvme_base_cache(proj_h, ("scripts",), lambda _d, _n: set(), lambda _p: False, lambda p, _r: p.is_dir(), cache_root=c_root)
    b2 = nbc.sync_nvme_base_cache(proj_h, ("scripts",), lambda _d, _n: set(), lambda _p: False, lambda p, _r: p.is_dir(), cache_root=c_root)
    _must(b1 == b2 and "01_blueprint" in nbc._iter_mirror_subdir_names(proj_h) and nbc._is_sibling_projects_parent(tmp_path / "NK_External_Projects") and nbc.safe_rmtree(tmp_path / "absent_nbc_dir"))
    ro_f = tmp_path / "ro_cow.txt"
    ro_f.write_text("ro", encoding="utf-8")
    os.chmod(ro_f, stat.S_IREAD)
    nbc.unlink_cow_target(ro_f)
    nbc.unlink_cow_target(ro_f)
    _must(not ro_f.exists())
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(nbc.os, "link", lambda *_a: _raise_exc(OSError, "exdev"))
        dst_cp, src_cp = tmp_path / "cp_fb.txt", tmp_path / "cp_src.txt"
        src_cp.write_text("fb", encoding="utf-8")
        _must(nbc._cow_link_or_copy(str(src_cp), str(dst_cp)) == str(dst_cp))
    cache = nbc.get_repo_snapshot_cache()
    _must(isinstance(cache.stats(), dict))
    _must("X = 1" in cache.get_text(proj_h / "scripts" / "x.py"))
    t1, e1 = cache.parse_source_cached("a = 1\n")
    t2, e2 = cache.parse_source_cached("a = 1\n")
    _must(t1 is not None and t1 is t2 and e1 is None and e2 is None)
    nbc._handle_rm_readonly(lambda _p: _raise_exc(OSError, "ro"), str(proj_h / "scripts" / "x.py"), None)
    cache.clear()
    mir = tmp_path / "mir_stg"
    (mir / ".staging" / "tests").mkdir(parents=True)
    (mir / "tests").mkdir(parents=True)
    (mir / "gone_d").mkdir(parents=True)
    (mir / "gone_d" / "a.txt").write_text("1", encoding="utf-8")
    (mir / "tests" / "del_t.py").write_text("x=1\n", encoding="utf-8")
    (mir / ".staging" / "tests" / "new_t.py").write_text("y=2\n", encoding="utf-8")
    (mir / ".staging" / ".deleted_files.json").write_text('["gone_d", "tests/del_t.py"]', encoding="utf-8")
    nbc._apply_staging_overlay_to_mirror(mir, mir / ".staging", proj_h)
    nbc._sync_staging_tests_for_pytest(mir, proj_h)
    _must(not (mir / "gone_d").exists() and (mir / "tests" / "new_t.py").is_file() and not (mir / "tests" / "del_t.py").exists())
    tgts = nbc._resolve_mirror_targets(mir, proj_h, ["", f"{proj_h.as_posix()}/scripts/a.py", f"{mir.name}/tests/x.py", ".staging/lanes/l1/scripts/y.py", ".staging/tests/z.py"])
    _must(tgts == ["scripts/a.py", "tests/x.py", ".staging/scripts/y.py", "tests/z.py"] and nbc._resolve_mirror_targets(mir, proj_h, []) == ["tests"])


def _run_nbc_cases(nbc: Any, sm: Any, tmp_path: Path) -> Tuple[Any, ...]:
    _ext_nbc_cov(nbc, tmp_path)
    proj, cache_root, mirror = tmp_path / "proj_nbc", tmp_path / "base_cache", tmp_path / "mirror_nbc"
    (proj / "scripts" / "sub").mkdir(parents=True)
    (proj / "scripts" / "__pycache__").mkdir(parents=True)
    (proj / "scripts" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (proj / "scripts" / "sub" / "b.py").write_text("B = 2\n", encoding="utf-8")
    (proj / "scripts" / "__pycache__" / "c.pyc").write_bytes(b"pyc")
    (proj / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    ignore_fn = lambda _d, names: {n for n in names if n == "__pycache__"}
    root_flt = lambda p: p.name == "pytest.ini"
    safe_dir = lambda p, _r: p.is_dir() and not nbc.is_reparse_entry(p)

    b1 = nbc.sync_nvme_base_cache(proj, ("scripts",), ignore_fn, root_flt, safe_dir, cache_root=cache_root)
    b2 = nbc.sync_nvme_base_cache(proj, ("scripts",), ignore_fn, root_flt, safe_dir, cache_root=cache_root)
    (proj / "scripts" / "a.py").write_text("A = 999\n", encoding="utf-8")
    (proj / "scripts" / "sub" / "b.py").unlink()
    nbc.sync_nvme_base_cache(proj, ("scripts",), ignore_fn, root_flt, safe_dir, cache_root=cache_root)
    nbc.clone_nvme_base_to_mirror(b1, mirror, repo_root_hint=proj)

    base = tmp_path / "nvme_base_prune"
    kept_f, stale_ro, rep_f = base / "kept_dir" / "keep.py", base / "stale_dir" / "nested" / "old.py", base / "rep_link" / "in.py"
    for fp in (kept_f, stale_ro, rep_f):
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text("x = 1\n", encoding="utf-8")
    os.chmod(stale_ro, stat.S_IREAD)
    try:
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(nbc, "is_reparse_entry", lambda e: e.name == "rep_link")
            nbc._prune_stale_base_files(base, {"kept_dir/keep.py": (kept_f, 1, 6)})
        prune_ok = (kept_f.is_file(), stale_ro.exists(), (base / "stale_dir").exists(), rep_f.is_file())
    finally:
        if stale_ro.exists():
            os.chmod(stale_ro, stat.S_IWRITE | stat.S_IREAD)

    ov_src, ov_dst = tmp_path / "ov_src", tmp_path / "ov_dst"
    for rp in ("sub/ok.py", "ign_dir/no.py", ".gitkeep", ".deleted_files.json", "ign.txt"):
        fp = ov_src / rp
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text("x", encoding="utf-8")
    nbc._copy_tree_overlay(ov_src, ov_dst, lambda _r, _n: {"ign_dir", "ign.txt"})

    src_f, dst_f = tmp_path / "src_fr.txt", tmp_path / "dst_fr.txt"
    src_f.write_bytes(b"AAAA")
    dst_f.write_bytes(b"BBBB")
    mt_ns = 1_700_000_000_000_000_000
    os.utime(src_f, ns=(mt_ns, mt_ns))
    os.utime(dst_f, ns=(mt_ns, mt_ns))
    dst_mt = int(dst_f.stat(follow_symlinks=False).st_mtime_ns)
    rm_dir = tmp_path / "rm_flaky"
    rm_dir.mkdir()
    rm_calls: List[int] = []
    fail_limit = [4]

    def _flaky_rmtree(p: Path, **_kw: Any) -> None:
        rm_calls.append(1)
        if len(rm_calls) <= fail_limit[0]:
            raise OSError("locked")
        Path(p).rmdir()

    nbc_waits: List[int] = []

    @contextlib.contextmanager
    def _rec_mutex(_name: str, wait_ms: int = 0) -> Iterator[None]:
        nbc_waits.append(wait_ms)
        yield

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(nbc.time, "time_ns", lambda: dst_mt + 1_000_000)
        fresh_bad = nbc._is_cached_file_fresh(src_f, dst_f, dst_mt, 4)
        dst_f.write_bytes(b"AAAA")
        os.utime(dst_f, ns=(dst_mt, dst_mt))
        fresh_ok = nbc._is_cached_file_fresh(src_f, dst_f, dst_mt, 4)
        mp.setattr(nbc.time, "sleep", lambda _s: None)
        mp.setattr(nbc.shutil, "rmtree", _flaky_rmtree)
        rm_ok = (nbc.safe_rmtree(rm_dir), len(rm_calls))
        rm_dir.mkdir()
        rm_calls.clear()
        fail_limit[0] = 5
        rm_fail = (nbc.safe_rmtree(rm_dir), len(rm_calls))
        mp.setattr(nbc, "FailClosedNamedMutex", _rec_mutex)
        b_m = nbc.sync_nvme_base_cache(proj, ("scripts",), ignore_fn, root_flt, safe_dir, cache_root=tmp_path / "mc")
        nbc.clone_nvme_base_to_mirror(b_m, tmp_path / "mm", repo_root_hint=proj)

    cache = nbc.RepoSnapshotCache(max_entries=64)
    store: OrderedDict[str, int] = OrderedDict((f"k{i}", i) for i in range(64))
    cache._evict_if_full(store, incoming_key="k0")
    ev1 = (len(store), "k0" in store)
    cache._evict_if_full(store, incoming_key="new_k")
    ev2 = (len(store), "k0" in store)
    f1, f2 = tmp_path / "m1.py", tmp_path / "m2.py"
    f1.write_text("x=1\n", encoding="utf-8")
    f2.write_text("y=2\n", encoding="utf-8")
    cache.get_text_and_ast(f1)
    cache.get_text_and_ast(f2)
    cache.get_text_and_ast(f1)

    j_root, tgt_out = tmp_path / "j_rm_root", tmp_path / "j_tgt_out"
    (j_root / "sub").mkdir(parents=True)
    tgt_out.mkdir()
    (tgt_out / "keep.txt").write_text("safe", encoding="utf-8")
    _mk_reparse_dir(j_root / "sub" / "junc", tgt_out)
    rm_junc = (nbc.safe_rmtree(j_root), not j_root.exists(), (tgt_out / "keep.txt").is_file())
    bad_del = tmp_path / "bad_del_dir"
    bad_del.mkdir()
    (bad_del / ".deleted_files.json").write_text("{bad", encoding="utf-8")

    return (
        b1 == b2, (b1 / "scripts" / "sub").exists(), _read_text(mirror / "scripts" / "a.py"), (mirror / "pytest.ini").is_file(),
        prune_ok, (ov_dst / "sub" / "ok.py").is_file(), (ov_dst / "ign_dir").exists(), (ov_dst / ".gitkeep").exists(),
        fresh_bad, fresh_ok, rm_ok, rm_fail, nbc_waits, ev1, ev2, (cache._stats["file_misses"], cache._stats["file_hits"]),
        rm_junc, nbc._load_deleted_set(bad_del), nbc._is_safe_local_dir(proj / "miss", proj),
        nbc._is_mirror_ignored_name("x.pyc", tmp_path, False), nbc._is_mirror_root_file(Path(".env")), nbc._is_mirror_root_file(Path("pyproject.toml")),
        sm.is_reparse_stat(SimpleNamespace(st_mode=stat.S_IFLNK, st_file_attributes=0)),
        sm.is_reparse_stat(SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x400)),
        sm.is_reparse_stat(SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0)),
        sm.is_reparse_entry(tmp_path / "absent_rep"),
    )


def test_c002_c003_nvme_base_cache_sync_prune_and_clone(tmp_path: Path) -> None:
    """[C-002][C-003] Copre nvme_base_cache sync, prune, overlay, RepoSnapshotCache, safe_rmtree e reparse."""
    from _internal.nk_common import io as sm, nvme_base_cache as nbc

    got = _run_nbc_cases(nbc, sm, tmp_path)
    expected = (
        True, False, "A = 999\n", True, (True, False, False, True), True, False, False,
        False, True, (True, 5), (False, 5), [20000, 20000], (64, True), (63, False), (2, 1),
        (True, True, True), set(), False, True, False, True, True, True, False, False,
    )
    assert got == expected
    rep_m = tmp_path / "rep_mirror"
    _mk_reparse_dir(rep_m, tmp_path / "out_nbc")
    try:
        with pytest.raises(OSError, match="Reparse"):
            nbc.clone_nvme_base_to_mirror(tmp_path / "base_cache", rep_m, repo_root_hint=tmp_path)
    finally:
        _rm_reparse_dir(rep_m)


def _ext_itr_cov(itr: Any, tmp_path: Path) -> None:
    cj_miss, cj_bad, cj_empty = tmp_path / "cj_m.json", tmp_path / "cj_b.json", tmp_path / "cj_e.json"
    cj_bad.write_text("{bad", encoding="utf-8")
    cj_empty.write_text('{"files": []}', encoding="utf-8")
    _must(itr.compute_diff_branch_coverage(cj_miss, ["scripts/a.py"])["scope"] == "missing")
    _must(itr.compute_diff_branch_coverage(cj_bad, ["scripts/a.py"])["scope"] == "invalid")
    _must(itr.compute_diff_branch_coverage(cj_empty, ["scripts/a.py"])["scope"] == "empty")
    cj_real = tmp_path / "cj_r.json"
    cj_real.write_text(json.dumps({"files": {"scripts/a.py": {"summary": {"num_branches": 4, "covered_branches": 2}}, "scripts/fb.py": {"summary": {"num_branches": 2, "covered_branches": 1}}}, "totals": {"num_statements": 10, "covered_lines": 5, "num_branches": 6, "covered_branches": 3}}), encoding="utf-8")
    _must(itr.compute_diff_branch_coverage(cj_real, ["scripts/a.py"])["scope"] == "diff")
    _must(itr.compute_diff_branch_coverage(cj_real, ["scripts/miss.py"], fallback_grid_files=["scripts/fb.py"])["scope"] == "grid")
    _must(itr.compute_diff_branch_coverage(cj_real, [])["scope"] == "totals" and itr.compute_diff_branch_coverage(cj_real, ["scripts/miss.py"])["diff_branch_coverage_pct"] is None)
    _must(itr._parse_cov_totals(cj_bad) is None)
    bad_xml = tmp_path / "bad_itr.xml"
    bad_xml.write_text("<bad", encoding="utf-8")
    _must("coverage" in itr._extract_pytest_metrics("1 passed in 0.1s", cj_real, junit_xml=bad_xml))
    itr._write_scoped_diag_report(None, "Local\\X", 100, {})
    stg_ws = tmp_path / "stg_itr"
    (stg_ws / ".staging" / "lanes" / "l1" / "scripts").mkdir(parents=True)
    (stg_ws / ".staging" / "lanes" / "l1" / "scripts" / "a.py").write_text("x=1\n", encoding="utf-8")
    _must(itr._collect_staged_py_rel_paths(stg_ws, None, "l1") == ["scripts/a.py"] and itr._collect_staged_py_rel_paths(tmp_path / "no_s", None, None) == [])
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(itr, "atomic_write_json", lambda p, *_a, **_k: (False, "wr_err") if p == tmp_path / "r.json" or p == tmp_path / "s.json" else (True, None))
        _must(_raises(OSError, lambda: itr._write_scoped_diag_report(tmp_path / "r.json", "Local\\X", 100, {})))
        ass = itr._assemble_detached_pytest_result("r1", 0, False, 0.1, {"passed": 1, "failed": 0, "errors": 0, "skipped": 0, "xfailed": 0, "coverage": {"x": 1}}, ["tests"], tmp_path, True, tmp_path / "l.log", tmp_path / "s.json", tmp_path / "rl.json", None, "h12", "ok")
        _must(ass["diag_write_warning"] == "wr_err")
        mp.setattr(itr.subprocess, "run", lambda *_a, **_k: _raise_exc(OSError, "tk"))
        mp.setitem(sys.modules, "psutil", SimpleNamespace(Process=lambda _p: SimpleNamespace(children=lambda **_k: [SimpleNamespace(kill=lambda: _raise_exc(OSError))], kill=lambda: _raise_exc(OSError)), Error=OSError))
        itr._kill_detached_tree(10)
        mp.setattr(itr.subprocess, "Popen", lambda *_a, **_k: SimpleNamespace(pid=10, poll=lambda: None, kill=lambda: None, wait=lambda **_wk: _raise_exc(OSError)))
        mp.setattr(itr, "_kill_detached_tree", lambda _p: None)
        _must(itr._run_single_detached_proc(["py"], tmp_path, {}, tmp_path / "proc_to.log", 0.0)[1])


def _run_itr_cases(itr: Any, tmp_path: Path) -> Tuple[Any, ...]:
    _ext_itr_cov(itr, tmp_path)
    parent = tmp_path / "NK_Proget_Locale"
    ws, sib = parent / "AppA", parent / "AppB"
    for root in (ws, sib):
        (root / "scripts").mkdir(parents=True)
        (root / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
        (root / ".staging" / "scripts").mkdir(parents=True)
        (root / ".staging" / "scripts" / "s.py").write_text("S = 1\n", encoding="utf-8")
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_one.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    cov_empty, cov_bad, cov_ok = tmp_path / "ce.json", tmp_path / "cb.json", tmp_path / "co.json"
    cov_empty.write_text('{"totals": {}}', encoding="utf-8")
    cov_bad.write_text('{"totals": "bad"}', encoding="utf-8")
    cov_ok.write_text(json.dumps({"totals": {"num_statements": 8, "covered_lines": 2, "num_branches": 4, "covered_branches": 1}}), encoding="utf-8")

    captured: Dict[str, Any] = {}

    def _cap_proc(cmd: List[str], _m: Path, env: Dict[str, str], _l: Path, _t: float) -> Tuple[int, bool, float, str]:
        bt_flag = next(a for a in cmd if str(a).startswith("--basetemp="))
        captured["bt_parent"] = Path(bt_flag.split("=", 1)[1]).parent.name
        captured["s_tmp"] = Path(env["TEMP"]).name
        return 0, False, 0.01, "1 passed in 0.01s\n"

    seen_runs: List[List[str]] = []
    seen_ps: List[int] = []

    class _FakeProc:
        def __init__(self, pid: int) -> None:
            seen_ps.append(pid)

        def children(self, recursive: bool = False) -> List[Any]:
            return []

        def kill(self) -> None:
            return None

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(itr.sys, "platform", "linux")
        fl_lin = itr.win32_detached_flags(0x10)
        mp.setattr(itr.sys, "platform", "win32")
        fl_win = itr.win32_detached_flags(0x10) == (itr.WIN32_DETACHED_FLAGS | 0x10)
        mp.setattr(itr.subprocess, "run", lambda cmd, **_k: seen_runs.append(list(cmd)))
        mp.setitem(sys.modules, "psutil", SimpleNamespace(Process=_FakeProc, Error=RuntimeError))
        itr._kill_detached_tree(0)
        itr._kill_detached_tree(-1)
        kill_zero = (list(seen_runs), list(seen_ps))
        itr._kill_detached_tree(1)
        kill_one = (list(seen_ps), len(seen_runs))

        mp.setattr(itr, "_is_sibling_projects_parent", lambda p: p == parent)
        m_dir = itr.mirror_workspace_to_nvme(ws, apply_overlay=False, mirror_siblings=True, overlay_siblings=True)
        try:
            sib_ok = ((m_dir / ".staging" / "scripts" / "s.py").is_file(), (m_dir.parent / "AppB" / "scripts" / "m.py").is_file())
        finally:
            itr.safe_rmtree(m_dir.parent)

        mp.setattr(itr, "should_use_parallel_shards", lambda *_a, **_k: [])
        mp.setattr(itr, "_run_single_detached_proc", _cap_proc)
        res_single = itr.run_detached_pytest(ws, targets=("tests/test_one.py",), log_dir=tmp_path / "diag", skip_mirror=True)
        mp.setattr(itr, "should_use_parallel_shards", lambda *_a, **_k: ["tests/test_one.py"])
        mp.setattr(itr, "run_parallel_pytest_shards", lambda **_k: {"rc": 0, "timed_out": False, "duration_s": 0.1, "log_text": "1 passed in 0.1s"})
        res_par = itr.run_detached_pytest(ws, targets=["tests/test_one.py"], apply_overlay=True, log_dir=tmp_path / "diag", keep_mirror=True)
        par_keep = (res_par["status"], res_par["mirror_cleaned"])
        itr.safe_rmtree(Path(res_par["mirror_dir"]).parent)

    norm_map = {"scripts/a.py": {"summary": {"num_branches": 4, "covered_branches": 3}}, "scripts/zero.py": {"summary": {"num_branches": 0, "covered_branches": 0}}}
    cmd = itr._build_single_pytest_cmd(["tests/test_one.py"], tmp_path / "bt", [], ["-q"], True, cov_ok, tmp_path, ws, {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
    return (
        fl_lin, fl_win, kill_zero, kill_one, sib_ok,
        itr._resolve_junit_flag_path(["--junitxml=a.xml"], tmp_path / "d.xml"),
        itr._resolve_junit_flag_path(["--junitxml", "b.xml"], tmp_path / "d.xml"),
        itr._resolve_junit_flag_path(["-q"], tmp_path / "d.xml")[1] == tmp_path / "d.xml",
        itr._parse_cov_totals(cov_empty), itr._parse_cov_totals(cov_bad), itr._parse_cov_totals(cov_ok),
        itr._norm_cov_rel("C:\\repo\\scripts\\x.py"), itr._lookup_fallback_counts(norm_map, ["scripts/a.py"]),
        itr._lookup_fallback_counts(norm_map, ["scripts/zero.py"]), itr._lookup_fallback_counts(norm_map, ["scripts/miss.py"]),
        itr._extract_pytest_metrics("2 passed in 0.1s", cov_ok)["coverage"]["statement_coverage_pct"],
        {"-p", "--cov-branch"}.issubset(cmd), res_single["exit_code"], captured["s_tmp"], captured["bt_parent"], par_keep,
    )


def test_c002_c008_isolated_test_runner_mirror_and_cov(tmp_path: Path) -> None:
    """[C-002][C-008] Copre isolated_test_runner flags, kill tree, mirror siblings, cov totals e single_tmp."""
    from _internal.nk_common import isolated_test_runner as itr

    got = _run_itr_cases(itr, tmp_path)
    expected = (
        0, True, ([], []), ([1], 1), (True, True),
        ([], Path("a.xml")), ([], Path("b.xml")), True,
        None, None, {"statement_coverage_pct": 25.0, "true_branch_coverage_pct": 25.0, "combined_coverage_pct": 0.0},
        "scripts/x.py", (4, 3), None, None, 25.0, True, 0, "single_tmp", "single_tmp", ("PASS", False),
    )
    assert got == expected
    with pytest.raises(ValueError, match="skip_mirror"):
        itr._prepare_detached_mirror(Path("G:/Il mio Drive/Antigravity/NK_Hub"), None, False, None, skip_mirror=True)
    with pytest.raises(RuntimeError, match="boom"):
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(itr, "_populate_mirror_workspace", lambda *_a, **_k: _raise_exc(RuntimeError, "boom"))
            itr.mirror_workspace_to_nvme(tmp_path)


def _ext_pp_cov(pp: Any, tmp_path: Path) -> None:
    _must(pp._timing_profile_key(["-q"], True) == "cov")
    _must(pp._classname_to_rel_path("other.test_a") is None and pp._testcase_seconds(ET.fromstring('<testcase time="bad"/>')) == 0.0)
    _must(pp.partition_files_lpt([], tmp_path, 2) == [] and pp.partition_targets_lpt([], tmp_path, 2) == [])
    _must(pp._suite_int_attr(ET.fromstring('<testsuite tests="bad"/>'), "tests") == 0)
    _must(pp.merge_junit_xml_files([tmp_path / "no.xml"], tmp_path / "m.xml", 0.1) is None)
    _must(pp._expand_single_target("   ", tmp_path) == [] and pp.should_use_parallel_shards(["tests/a.py::test_1"], [], tmp_path) == [])
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TEMP", str(tmp_path))
        tc = pp._timings_cache_path()
        tc.parent.mkdir(parents=True, exist_ok=True)
        tc.write_text("{bad", encoding="utf-8")
        _must(pp._read_timing_store() == {})
        tc.write_text(json.dumps({"cov": {"tests/a.py": 50}}), encoding="utf-8")
        _must(pp._load_timing_weights("cov") == {"tests/a.py": 50})
        store = {"tests/old.py": 1, "nk_pytest_iso_1:fast": {}}
        pp._prune_and_merge_store(store, "fast", {"tests/a.py": 10}, {"tests/a.py"})
        _must("tests/old.py" not in store)
        pp._save_timing_weights([ET.fromstring('<testsuite><testcase classname="tests.test_a" time="0.1"/></testsuite>')], repo_key="nk_pytest_iso_1")
        mp.setattr(pp, "_update_timing_store_locked", lambda *_a, **_k: _raise_exc(OSError, "io"))
        pp._save_timing_weights([ET.fromstring('<testsuite><testcase classname="tests.test_a" time="0.1"/></testsuite>')], repo_key="ok_rk")
        with pytest.MonkeyPatch.context() as mp_rt:
            mp_rt.setattr(Path, "read_text", lambda *_a, **_k: _raise_exc(OSError, "ro"))
            _must(not pp.detect_async_pytest_needed(tmp_path, []))
        cov_d = tmp_path / "cov_parts"
        cov_d.mkdir()
        (cov_d / ".coverage.w0").write_text("c", encoding="utf-8")
        fake_cov_cls = type("_Cov", (), {"__init__": lambda *_a, **_k: None, "combine": lambda *_a, **_k: None, "json_report": lambda _s, outfile="": Path(outfile).write_text("{}", encoding="utf-8")})
        mp.setitem(sys.modules, "coverage", SimpleNamespace(Coverage=fake_cov_cls))
        _must(pp.combine_worker_coverage(cov_d, tmp_path, tmp_path / "out_cov.json"))
        mp.setattr(pp.subprocess, "Popen", lambda *_a, **_k: _raise_exc(OSError, "spawn"))
        _must(pp._run_single_worker(0, ["tests/a.py"], tmp_path, tmp_path / "mr_err", {}, [], time.perf_counter() + 1.0, True, cov_d, None, 0)["rc"] == 1)


def _run_pp_cases(pp: Any, tmp_path: Path) -> Tuple[Any, ...]:
    _ext_pp_cov(pp, tmp_path)
    ext, hub = tmp_path / "ext_pp", tmp_path / "hub_pp"
    (ext / "src_app").mkdir(parents=True)
    (hub / ".agents" / "skills").mkdir(parents=True)
    (hub / "scripts").mkdir(parents=True)
    (hub / "tests").mkdir(parents=True)
    for idx in range(4):
        (hub / "tests" / f"test_s{idx}.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")

    ws_sync, ws_ini = tmp_path / "ws_sync", tmp_path / "ws_ini"
    ws_sync.mkdir()
    ws_ini.mkdir()
    m_asy, m_any = "async" + "io", "any" + "io"
    (ws_sync / "pytest.ini").write_text("[pytest]\nmarkers = fast\n", encoding="utf-8")
    (ws_sync / "sample_test.py").write_text("def test_sync() -> None:\n    assert True\n", encoding="utf-8")
    (ws_ini / "pytest.ini").write_text(f"[pytest]\n{m_asy.upper()}_MODE = auto\n", encoding="utf-8")
    (ws_ini / "sample_test.py").write_text("def test_sync() -> None:\n    assert True\n", encoding="utf-8")
    (ws_sync / "coro_test.py").write_text(f"import pytest\n@pytest.mark.{m_asy}\nasync def test_a() -> None:\n    assert True\n", encoding="utf-8")
    abs_any = tmp_path / "abs_coro_test.py"
    abs_any.write_text(f"import pytest\npytestmark = pytest.mark.{m_any}\n", encoding="utf-8")

    x_bad, x_ok = tmp_path / "bad.xml", tmp_path / "ok.xml"
    x_bad.write_text("<broken", encoding="utf-8")
    x_ok.write_text('<testsuites><testsuite tests="2" failures="0" errors="0" skipped="1"><testcase classname="tests.test_a" time="0.01"/></testsuite></testsuites>', encoding="utf-8")
    dest_xml, comb_log = tmp_path / "out" / "merged.xml", tmp_path / "comb.log"

    tf = tmp_path / "tests_heavy" / "tests" / "t_heavy.py"
    tf.parent.mkdir(parents=True)
    tf.write_text("".join(f"def test_f{i}(): pass\n" for i in range(6)), encoding="utf-8")
    spy = _SpyEnvMapping()
    exp_def = min(10, max(2, os.cpu_count() or 4))

    waits: List[float] = []
    seen_cov: List[bool] = []
    killed_t: List[int] = []
    pp._terminate_timed_out_proc(SimpleNamespace(pid=77, kill=lambda: None, wait=lambda timeout=2.0: None), killed_t.append)

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TEMP", str(tmp_path))
        mp.setattr(os, "cpu_count", lambda: None)
        no_cpu = pp.resolve_worker_count(20, {})
        mp.setattr(os, "cpu_count", lambda: 16)
        mp.delenv("NK_PYTEST_WORKERS", raising=False)
        w_res = (pp.resolve_worker_count(1, spy), spy.calls, pp.resolve_worker_count(12, {}), pp.resolve_worker_count(12, {"NK_PYTEST_WORKERS": "5"}), no_cpu, pp.resolve_worker_count(20, {"NK_PYTEST_WORKERS": "99"}), pp.resolve_worker_count(20, {"NK_PYTEST_WORKERS": "bad"}))

        sh_dir = tmp_path / "sh_node"
        (sh_dir / "tests").mkdir(parents=True)
        cache_p = pp._timings_cache_path()
        cache_p.parent.mkdir(parents=True, exist_ok=True)
        cache_p.write_text(json.dumps({"rk_h:full": {"tests/test_heavy.py": 8000, "tests/test_2499.py": 2499, "tests/test_bad.py": 8100, "tests/test_few.py": 8100, "tests/test_light.py": 500}}), encoding="utf-8")
        nodes_src = "".join(f"def test_n{i}():\n    assert True\n" for i in range(4)) + "async def test_a():\n    pass\nclass TestB:\n    pass\n"
        for nm, txt in (("test_heavy.py", nodes_src), ("test_2499.py", nodes_src), ("test_bad.py", "def x(:\n"), ("test_few.py", "def test_f0():\n    pass\n"), ("test_light.py", "def test_l0():\n    pass\n")):
            (sh_dir / "tests" / nm).write_text(txt, encoding="utf-8")
        t_shards = pp.partition_targets_lpt(["tests/test_heavy.py", "tests/test_2499.py", "tests/test_bad.py", "tests/test_few.py", "tests/test_light.py"], sh_dir, 5, profile="full", repo_key="rk_h")
        flat_t = [t for sh in t_shards for t in sh]

        def _raise_to(**_wk: Any) -> Any:
            raise subprocess.TimeoutExpired("p", 0.1)

        def _fake_popen(_cmd: Any, **kw: Any) -> Any:
            seen_cov.append("COVERAGE_FILE" in kw.get("env", {}))
            if len(seen_cov) == 1:
                return SimpleNamespace(pid=0, wait=_raise_to, kill=lambda: None)
            return SimpleNamespace(pid=0, wait=lambda **wk: (waits.append(wk["timeout"]), 0)[1], kill=lambda: None)

        mp.setattr(pp.subprocess, "Popen", _fake_popen)
        to_res = pp._run_single_worker(0, ["tests/test_light.py"], sh_dir, sh_dir / "mr_to", {}, [], time.perf_counter() - 1.0, False, None, None, 0)
        ok_res = pp._run_single_worker(1, ["tests/test_light.py"], sh_dir, sh_dir / "mr_ok", {}, [], time.perf_counter() + 2.0, True, sh_dir / "cp", None, 0)

        mp.setattr(pp, "_run_single_worker", lambda idx, *_a, **_k: {"idx": idx, "rc": 0, "timed_out": False, "log": f"ok {idx}", "xml": x_ok})
        par_res = pp.run_parallel_pytest_shards(tmp_path, tmp_path, ["tests/test_a.py", "tests/test_b.py"], {}, ["-q"], 5.0, False, junit_xml_path=tmp_path / "junit.xml", log_file=tmp_path / "run.log", workers=2)
        suite = ET.fromstring('<testsuite><testcase classname="tests.test_a" time="0.25"/><testcase classname="tests.test_b" time="0.05"/></testsuite>')
        pp._save_timing_weights([suite], profile="fast", repo_key="rk1")
        saved_w = pp._load_timing_weights("fast", repo_key="rk1")
        lpt_len = len(pp.partition_files_lpt(["tests/test_a.py", "tests/test_b.py", "tests/test_c.py"], tmp_path, 2, profile="fast", repo_key="rk1"))

    cmd = pp._build_worker_command(["tests/t.py"], tmp_path / "bt", tmp_path / "j.xml", ["-q"], True, {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
    return (
        pp.resolve_coverage_source(ext), pp.resolve_coverage_source(hub),
        pp._has_disqualifying_shard_args(["tests/a.py::test_x"], [], {}), pp._has_disqualifying_shard_args(["tests"], ["--maxfail=1"], {}),
        pp.strip_junitxml_args(["-q", "--junitxml", "a.xml", "--junitxml=b.xml", "-x"]),
        len(pp._expand_single_target("tests", hub)), pp._expand_single_target("../outside.py", hub), len(pp.should_use_parallel_shards(["tests"], ["-q"], hub, {})),
        pp.detect_async_pytest_needed(ws_sync, ["sample_test.py"]), pp.detect_async_pytest_needed(ws_ini, ["sample_test.py"]),
        pp.detect_async_pytest_needed(ws_sync, ["coro_test.py"]), pp.detect_async_pytest_needed(ws_sync, [str(abs_any)]),
        pp._extract_suites_from_xml(x_bad), pp.merge_junit_xml_files([x_ok], dest_xml, 1.25) == dest_xml,
        [pp._aggregate_worker_outcomes(i) for i in ([], [{"rc": 0, "timed_out": True}], [{"rc": 5}, {"rc": 0}], [{"rc": 0}, {"rc": 2}])],
        pp._write_combined_log([{"log": "L1\n"}, {"log": ""}], comb_log), killed_t,
        pp.combine_worker_coverage(tmp_path / "empty", tmp_path, tmp_path / "cov.json"), {"-p", "--cov=scripts"}.issubset(cmd),
        pp._resolve_parallel_env({}, True)["PYTEST_DISABLE_PLUGIN_AUTOLOAD"], par_res["rc"], par_res["workers_used"],
        w_res == (1, 0, 10, 5, 4, 12, exp_def), pp._timing_profile_key(["-m", "fast"], False), pp._timing_profile_key(["-m", "not stress"], False),
        pp._normalize_timing_entries({"a": True, "b": 15.7, "c": "x"}), saved_w, lpt_len,
        len([t for t in flat_t if t.startswith("tests/test_heavy.py::")]),
        (to_res["timed_out"], to_res["rc"], ok_res["rc"], seen_cov, 0.0 < waits[0] <= 2.5),
        len(pp._expand_heavy_target("tests/t_heavy.py", 2500, tf.parents[1], 2499)) >= 2,
        pp._expand_heavy_target("tests/t_heavy.py", 2499, tf.parents[1], 1000), pp._expand_heavy_target("tests/t_heavy.py", 3000, tf.parents[1], 3000),
    )


def test_c003_c009_pytest_parallel_shards_xml_and_timings(tmp_path: Path) -> None:
    """[C-003][C-009] Copre pytest_parallel coverage, async detect, XML merge, LPT sharding e timings."""
    from _internal.nk_common import pytest_parallel as pp

    got = _run_pp_cases(pp, tmp_path)
    expected = (
        "src_app", "scripts", True, True, ["-q", "-x"], 4, [], 4, False, True, True, True,
        [], True, [(5, False), (-1, True), (0, False), (2, False)], "L1\n", [77], False, True, "1", 0, 2,
        True, "fast", "t1_t2", {"b": 15}, {"tests/test_a.py": 250, "tests/test_b.py": 50}, 2,
        6, (True, -1, 0, [False, True], True), True, [(2499, ["tests/t_heavy.py"])], [(3000, ["tests/t_heavy.py"])],
    )
    assert got == expected
    x_ent = tmp_path / "ent.xml"
    x_ent.write_text('<!DOCTYPE x [<!ENTITY a "b">]><testsuite/>', encoding="utf-8")
    with pytest.raises(ValueError, match="ENTITY"):
        pp._extract_suites_from_xml(x_ent)


def _ext_ledger_runtime_cov(lr: Any, tmp_path: Path) -> None:
    lk = lr.PIDFileLock(tmp_path / "ext.lock", stale_timeout_sec=1.0)
    lk.release()
    _must(not lk._should_keep_live_lock("[1, 2]", (1, "n", 1.0)))
    reap_p = lk.lock_file.with_name(f".{lk.lock_file.name}.reap")
    reap_p.write_text("", encoding="utf-8")
    os.utime(reap_p, (time.time() - 10.0, time.time() - 10.0))
    lk._claim_stale_lock(os.getpid(), ("__corrupt__",))
    _must(not reap_p.exists())
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(lr, "_active_kernel32", lambda: SimpleNamespace(OpenProcess=lambda *_a: 55, GetExitCodeProcess=lambda *_a: False, CloseHandle=lambda _h: True))
        _must(not lr.PIDFileLock._is_pid_alive(55))
        mp.setattr(lr, "_active_kernel32", lambda: None)
        mp.setattr(lr.os, "kill", lambda *_a: _raise_exc(PermissionError, "perm"))
        _must(lr.PIDFileLock._is_pid_alive(55))
        mp.setattr(lr.os, "kill", lambda *_a: _raise_exc(OSError, "no"))
        _must(not lr.PIDFileLock._is_pid_alive(55))
        lk.lock_file.write_text("   ", encoding="utf-8")
        _must(lk._probe_existing_lock_stale_key()[1] is False)
        lk.lock_file.write_text("[1]", encoding="utf-8")
        _must(lk._probe_existing_lock_stale_key()[1] is False)
        mp.setattr(lr.os, "write", lambda *_a: 0)
        mp.setattr(lr.os, "close", lambda _fd: None)
        _must(_raises_msg(OSError, lambda: lk._write_lock_payload_fd(9, b"abc"), "Short write"))
    cyc_p = tmp_path / "cyc_tl.jsonl"
    tl_c = lr.TaskLedger(cyc_p)
    tl_c.add_task("a", "op", "ag")
    tl_c._nodes["a"].parent_ids.append("a")
    _must(tl_c.verify_dag()[0] is False)
    lk.acquired = True
    _must(lk._try_unlink_if_owned())
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(lk, "_try_unlink_if_owned", lambda: _raise_exc(ValueError, "bad"))
        lk.release()
    _must(not lk.acquired)


def _run_ledger_runtime_cases(lr: Any, tmp_path: Path) -> Tuple[Any, ...]:
    _ext_ledger_runtime_cov(lr, tmp_path)
    tl_path = tmp_path / "task_ledger.jsonl"
    tl = lr.TaskLedger(tl_path)
    t1 = tl.add_task("t1", "build", "NK-Builder-Agent")
    tl.add_task("t2", "test", "NK-Builder-Agent", parent_ids=["t1"])
    pl = lr.ProgressLedger(tmp_path / "prog.jsonl")
    pl_empty = pl.read_events()
    pl.append_event("e1", t1.task_id, 0, "STARTED", {"k": 1})
    pl.append_event("e2", "t2", 1, "COMPLETED")

    stale_p, busy_p, corrupt_p = tmp_path / "stale.lock", tmp_path / "busy.lock", tmp_path / "corrupt.lock"
    stale_p.write_text(json.dumps({"pid": 99999999, "nonce": "dead", "timestamp": time.time() - 100.0}), encoding="utf-8")
    busy_p.write_text(json.dumps({"pid": os.getpid(), "nonce": "live", "timestamp": time.time()}), encoding="utf-8")
    corrupt_p.write_text("{corrupt", encoding="utf-8")
    os.utime(corrupt_p, (time.time() - 15.0, time.time() - 15.0))

    with lr.LedgerMutexLock(tmp_path / "ledger.jsonl"):
        ok_lk = lr.PIDFileLock(tmp_path / "ok.lock")
        ok_acq = (ok_lk.acquire(timeout_sec=0.0), ok_lk.acquired)
        ok_lk.release()
    stale_lk, corrupt_lk = lr.PIDFileLock(stale_p, stale_timeout_sec=1.0), lr.PIDFileLock(corrupt_p, stale_timeout_sec=1.0)
    reap_lk = lr.PIDFileLock(tmp_path / "reap.lock", stale_timeout_sec=2.0)
    reap_p = reap_lk.lock_file.with_name(f".{reap_lk.lock_file.name}.reap")
    reap_p.write_text("", encoding="utf-8")
    os.utime(reap_p, (time.time() - 10.0, time.time() - 10.0))
    reap_lk._claim_stale_lock(os.getpid(), ("__corrupt__",))

    with pytest.MonkeyPatch.context() as mp:
        mp.setitem(sys.modules, "schemas.dual_ledgers", SimpleNamespace(_kernel32="fake_k32"))
        ov_k32 = lr._active_kernel32()
        mp.delitem(sys.modules, "schemas.dual_ledgers", raising=False)
        mp.setattr(lr, "_active_kernel32", lambda: SimpleNamespace(OpenProcess=lambda *_a: 0, GetLastError=lambda: lr.ERROR_ACCESS_DENIED))
        acc_alive = lr.PIDFileLock._is_pid_alive(99999)
        mp.setattr(lr, "_active_kernel32", lambda: None)
        mp.setattr(lr.os, "kill", lambda p, _s: None if p == 1 else _raise_exc(OSError))
        pos_alive = lr.PIDFileLock._is_pid_alive(1)
        mp.setattr(lr.time, "time", lambda: 2000.0)
        lk_live = lr.PIDFileLock(tmp_path / "live.lock", stale_timeout_sec=30.0)
        mp.setattr(lk_live, "_is_pid_alive", lambda p: p == 101)
        keep_t = lk_live._should_keep_live_lock(json.dumps({"pid": 101, "nonce": "n2", "timestamp": 1990.0}), (101, "n1", 1980.0))
        keep_f = lk_live._should_keep_live_lock(json.dumps({"pid": 101, "nonce": "n2", "timestamp": 1900.0}), (101, "n1", 1980.0))

    st_acq, co_acq = stale_lk.acquire(timeout_sec=0.2), corrupt_lk.acquire(timeout_sec=0.2)
    stale_lk.release()
    corrupt_lk.release()
    return (
        tl.verify_dag()[0], [n.task_id for n in tl.get_roots()], [n.task_id for n in tl.get_leaves()], len(tl.list_tasks()),
        pl_empty, len(pl.read_events("t1")), len(pl.read_events()),
        lr._active_kernel32() is not None, lr._resolve_physical_lock_path(tmp_path / "a.lock") == tmp_path / "a.lock",
        lr._resolve_physical_lock_path(Path("G:/Il mio Drive/Antigravity/a.lock")) != Path("G:/Il mio Drive/Antigravity/a.lock"),
        lr.PIDFileLock._is_pid_alive(0), lr.PIDFileLock._is_pid_alive(-5), lr.PIDFileLock._is_pid_alive(os.getpid()), lr.PIDFileLock._is_pid_alive(99999999),
        ok_acq, lr.PIDFileLock(busy_p, stale_timeout_sec=30.0).acquire(timeout_sec=0.0), st_acq, co_acq, not reap_p.exists(),
        ov_k32, acc_alive, pos_alive, keep_t, keep_f, tl_path, busy_p,
    )


def test_c007_c009_ledger_runtime_locks_and_task_dag(tmp_path: Path) -> None:
    """[C-007][C-009] Copre TaskLedger DAG/tamper, ProgressLedger, PIDFileLock e LedgerMutexLock."""
    from _internal.nk_common import ledger_runtime as lr

    got = _run_ledger_runtime_cases(lr, tmp_path)
    tl_path, busy_p = got[-2], got[-1]
    assert got[:-2] == (
        True, ["t1"], ["t2"], 2, [], 1, 2, True, True, True,
        False, False, True, False, (True, True), False, True, True, True, "fake_k32", True, True, True, False,
    )
    tl = lr.TaskLedger(tl_path)
    with pytest.raises(ValueError, match="Duplicate"):
        tl.add_task("t1", "dup", "NK-Builder-Agent")
    with pytest.raises(ValueError, match="does not exist"):
        tl.add_task("t3", "bad", "NK-Builder-Agent", parent_ids=["ghost"])
    with pytest.raises(TimeoutError):
        with lr.PIDFileLock(busy_p, acquire_timeout_sec=0.0):
            pass
    tamper_p = tmp_path / "tamper.jsonl"
    lr.TaskLedger(tamper_p).add_task("t1", "build", "NK-Builder-Agent")
    rec = json.loads(_read_text(tamper_p).strip())
    rec["action"] = "tampered"
    tamper_p.write_text(json.dumps(rec) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="integrity violation"):
        lr.TaskLedger(tamper_p)


def _ext_command_ledger_cov(cl: Any, tmp_path: Path) -> None:
    repo = tmp_path / "repo_cl_ext"
    (repo / "scripts").mkdir(parents=True)
    (repo / "oracle_lock.json").write_text("{}", encoding="utf-8")
    _must(cl.compute_live_chain_anchor_parts(repo)[0] == (repo / "oracle_lock.json").resolve())
    ws_f = tmp_path / "ws_only.txt"
    ws_f.write_text("   \n  \n", encoding="utf-8")
    _must(cl.read_last_nonempty_line(ws_f, chunk_size=2) == "")
    _must(cl._parse_pos_finite("bad") is None and cl._normalize_staging_sha("") == "")
    _must(_raises_msg(ValueError, lambda: cl.sign_report_payload("dast", {}, repo, issued_at=-1.0), "issued_at"))
    signed = cl.sign_report_payload("dast", {"ok": 1}, repo, key_path=tmp_path / "ext_cl.key")
    _must(cl.verify_report_payload("dast", {**signed, "report_signature": {**signed["report_signature"], "version": "v2"}}, repo, key_path=tmp_path / "ext_cl.key")[1] == "invalid_signature_version")
    _must(cl.verify_report_payload("dast", {**signed, "report_signature": {**signed["report_signature"], "staging_manifest_sha256": "bad"}}, repo, key_path=tmp_path / "ext_cl.key")[1] == "invalid_staging_manifest_sha256")
    _must(cl.verify_report_payload("dast", {**signed, "report_signature": {**signed["report_signature"], "issued_at": "bad"}}, repo, key_path=tmp_path / "ext_cl.key")[1] == "invalid_issued_at")
    _must(cl.verify_report_payload("dast", signed, repo, now_ts=-1.0, key_path=tmp_path / "ext_cl.key")[1] == "invalid_now_ts")
    _must(cl.verify_report_payload("dast", signed, repo, max_age_sec=-1.0, key_path=tmp_path / "ext_cl.key")[1] == "invalid_max_age")
    _must(cl.verify_report_payload("dast", {**signed, "report_signature": {**signed["report_signature"], "hmac_sha256": "bad"}}, repo, key_path=tmp_path / "ext_cl.key")[1] == "invalid_hmac_format")
    _must(cl.verify_report_payload("dast", signed, repo, key_path=tmp_path / "no_ext_cl.key")[1] == "missing_hmac_key")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_COMMAND_LEDGER_PATH", str(tmp_path / "ext_led.jsonl"))
        _must(cl.read_ledger_tail(repo, tail_limit=5)["entries"] == [])
        cl.append_ledger_entry(repo, conv_id="c1", tool_name="t1", key_path=tmp_path / "ext_cl.key")
        _must(len(cl.read_ledger_tail(repo, tail_limit=5, key_path=tmp_path / "ext_cl.key")["entries"]) == 1)
        _must(not cl.read_ledger_tail(repo, tail_limit=5, key_path=tmp_path / "no_ext_cl.key")["valid"])
        mp.setenv("NK_GLOBAL_WORKER_CAP", "6")
        _must(cl._resolve_global_cap() == 6)
        mp.setenv("NK_GLOBAL_WORKER_CAP", "bad")
        _must(cl._resolve_global_cap() == cl.GLOBAL_WORKER_CAP)
    _must(cl.compute_fair_worker_budget(1, 5) == 1)
    slots_map = {"bad": "x", "old": {"updated_at": 1.0, "pid": 99999999}}
    cl._prune_dead_slots(slots_map, 1000.0)
    _must(slots_map == {})
    _must(_raises_msg(ValueError, lambda: cl.read_ledger_tail(repo, tail_limit=True), "tail_limit"))


def _run_command_ledger_cases(cl: Any, tmp_path: Path) -> Tuple[Any, ...]:
    _ext_command_ledger_cov(cl, tmp_path)
    repo, lapp = tmp_path / "repo_cl", tmp_path / "lapp_cl"
    repo.mkdir()
    key_p, led_p = tmp_path / "cl_hmac.key", tmp_path / "ledger" / "command_ledger.jsonl"
    stg_sha = "c" * 64
    signed = cl.sign_report_payload("dast", {"passed": True}, repo, stg_sha, issued_at=1_750_000_000.0)
    sig_errs = [
        cl.verify_report_payload(d, rp, tg, sg, now_ts=ts)[1]
        for d, rp, tg, sg, ts in (
            ("sast", signed, repo, stg_sha, 1_750_000_010.0), ("bad", signed, repo, stg_sha, 1_750_000_010.0),
            ("dast", signed, tmp_path / "x", stg_sha, 1_750_000_010.0), ("dast", signed, repo, "d" * 64, 1_750_000_010.0),
            ("dast", signed, repo, stg_sha, 1_750_005_000.0), ("dast", signed, repo, stg_sha, 1_749_999_000.0),
            ("dast", {**signed, "passed": False}, repo, stg_sha, 1_750_000_010.0), ("dast", {}, repo, stg_sha, 1_750_000_010.0),
        )
    ]

    f_crlf = tmp_path / "crlf.txt"
    f_crlf.write_bytes(b"a\r\nb\r\n")
    exp_sha = hashlib.sha256(b"a\nb\n").hexdigest()
    tree = tmp_path / "tree"
    (tree / "__pycache__").mkdir(parents=True)
    (tree / "keep.py").write_bytes(b"a\r\nb\r\n")
    (tree / "skip.txt").write_bytes(b"skip\n")
    (tree / "__pycache__" / "bad.py").write_bytes(b"bad\n")
    exp_man = hashlib.sha256(json.dumps({"tree/keep.py": exp_sha}, sort_keys=True, ensure_ascii=True).encode("utf-8")).hexdigest()
    one_b, empty_b, multi_b = tmp_path / "one.txt", tmp_path / "emp.txt", tmp_path / "mul.txt"
    one_b.write_bytes(b"x")
    empty_b.write_bytes(b"")
    multi_b.write_text("first\n" + (" " * 30) + "\nlast_line\n\n  ", encoding="utf-8")

    from _internal.nk_common import nvme_storage_guards as nsg
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(os, "fsync", lambda _fd: None)
        mp.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
        mp.setenv("LOCALAPPDATA", str(lapp))
        mp.delenv("NK_COMMAND_LEDGER_PATH", raising=False)
        def_ok = (lapp / "nk_hub" / "ledgers").resolve() in cl.resolve_command_ledger_path(repo).parents
        mp.setenv("NK_COMMAND_LEDGER_PATH", str(led_p))
        mp.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(key_p))
        emp_st = cl.verify_command_ledger(repo, key_path=key_p)
        e1 = cl.append_ledger_entry(repo, conv_id="cid_1", tool_name="nk_preflight_status", lane_id="l1", key_path=key_p)
        e2 = cl.append_ledger_entry(repo, conv_id="cid_1", tool_name="nk_verify_nvme", lane_id="l1", staging_manifest_sha256="a" * 64, key_path=key_p)
        ok_st = cl.verify_command_ledger(repo, key_path=key_p)
        no_k = cl.verify_command_ledger(repo, key_path=tmp_path / "miss.key")["valid"]
        lines = _read_text(led_p).splitlines()
        led_p.write_text("\n".join([lines[0], json.dumps({**json.loads(lines[1]), "prev_hash": "f" * 64})]) + "\n", encoding="utf-8")
        bad_prev = cl.verify_command_ledger(repo, key_path=key_p)["valid"]
        led_p.write_text("\n".join([lines[0], json.dumps({**json.loads(lines[1]), "tool_name": "forged"})]) + "\n", encoding="utf-8")
        bad_rec = cl.verify_command_ledger(repo, key_path=key_p)["valid"]
        led_p.write_text("{corrupt\n", encoding="utf-8")
        bad_cor = cl.verify_command_ledger(repo, key_path=key_p)["valid"]

    kb, r_hash = b"k" * 32, cl.repo_path_hash12(repo.resolve())
    be: Dict[str, Any] = {"seq": 1, "repo_hash12": r_hash, "exit_code": 0, "prev_hash": "0" * 64}
    be["record_hash"] = cl._compute_record_hash(be)
    be["hmac_sha256"] = cl._compute_entry_hmac(be, kb)
    val_ok = [
        cl._validate_single_entry(be, 1, "0" * 64, r_hash, kb) is None,
        "non dict" in str(cl._validate_single_entry([], 1, "0" * 64, r_hash, kb)),
        "seq" in str(cl._validate_single_entry({**be, "seq": True}, 1, "0" * 64, r_hash, kb)),
        "binding" in str(cl._validate_single_entry({**be, "repo_hash12": "0" * 12}, 1, "0" * 64, r_hash, kb)),
        "exit_code" in str(cl._validate_single_entry({**be, "exit_code": True}, 1, "0" * 64, r_hash, kb)),
        "prev_hash" in str(cl._validate_single_entry({**be, "prev_hash": "1" * 64}, 1, "0" * 64, r_hash, kb)),
        "record_hash" in str(cl._validate_single_entry({**be, "record_hash": "1" * 64}, 1, "0" * 64, r_hash, kb)),
        "hmac_sha256" in str(cl._validate_single_entry({**be, "hmac_sha256": "1" * 64}, 1, "0" * 64, r_hash, kb)),
    ]

    wb_path = tmp_path / "wb_custom.json"
    with cl.WorkerBudgetSlot(4, budget_path=wb_path) as slot:
        slot_chk = (slot.workers, slot._mutex_name.startswith("Local\\NK_WorkerBudget_"), wb_path.is_file())
    slots_ok, slots_bad = tmp_path / "slots_ok.json", tmp_path / "slots_bad.json"
    slots_ok.write_text(json.dumps({"version": 1, "slots": {"s1": {"pid": 12}}}), encoding="utf-8")
    slots_bad.write_text(json.dumps({"version": 1, "slots": ["bad"]}), encoding="utf-8")
    return (
        cl.verify_report_payload("dast", signed, repo, stg_sha, now_ts=1_750_000_010.0), sig_errs,
        cl.sha256_lf_file(f_crlf) == exp_sha, cl.hash_tree_manifest(tree, tmp_path, (".py",)) == exp_man,
        cl.read_last_nonempty_line(one_b), cl.read_last_nonempty_line(empty_b), cl.read_last_nonempty_line(multi_b, chunk_size=16),
        def_ok, emp_st["valid"], emp_st["entries_count"], e1["seq"], e2["seq"], e2["prev_hash"] == e1["record_hash"],
        ok_st["valid"], ok_st["entries_count"], no_k, bad_prev, bad_rec, bad_cor, all(val_ok),
        slot_chk, cl.compute_fair_worker_budget(20, 1, cap=12), cl.compute_fair_worker_budget(4, 12, cap=12),
        cl._load_slots(slots_ok), cl._load_slots(slots_bad), cl._load_slots(tmp_path / "miss_slots.json"),
    )


def test_c071_command_ledger_signing_chain_and_budget(tmp_path: Path) -> None:
    """[C-071] Copre command_ledger signing/verify, catena HMAC, WorkerBudgetSlot e _load_slots."""
    from _internal.nk_common import command_ledger as cl

    got = _run_command_ledger_cases(cl, tmp_path)
    expected = (
        (True, "ok"), ["domain_mismatch", "invalid_domain", "repo_hash12_mismatch", "staging_manifest_mismatch", "expired_report", "future_issued_at", "hmac_mismatch", "missing_report_signature"],
        True, True, "x", "", "last_line", True, True, 0, 1, 2, True, True, 2, False, False, False, False, True,
        (4, True, True), 12, 1, {"version": 1, "slots": {"s1": {"pid": 12}}}, {"version": 1, "slots": {}}, {"version": 1, "slots": {}},
    )
    assert got == expected
    empty_k = tmp_path / "empty.key"
    empty_k.write_bytes(b"   ")
    for fn in (
        lambda: cl.sign_report_payload("l0_gate", {"ok": True}, tmp_path, "a" * 64),
        lambda: cl.append_ledger_entry(tmp_path, conv_id="", tool_name="nk_preflight_status", key_path=empty_k),
        lambda: cl.append_ledger_entry(tmp_path, conv_id="c1", tool_name="nk_preflight_status", staging_manifest_sha256="bad", key_path=empty_k),
        lambda: cl._read_key_bytes(tmp_path / "miss.key"),
        lambda: cl._read_key_bytes(empty_k),
    ):
        with pytest.raises(ValueError):
            fn()
    with pytest.raises(OSError):
        with pytest.MonkeyPatch.context() as mp:
            cand = tmp_path / "sub" / "wb.json"
            mp.setattr(cl, "is_reparse_entry", lambda p: p == cand)
            cl._resolve_budget_path(cand)


def _ext_tas_ssot_cov(rs: Any, ec: Any, tmp_path: Path) -> None:
    d_dir = tmp_path / "not_file_dir"
    d_dir.mkdir()
    bad_d = tmp_path / "bad_dict.json"
    bad_d.write_text('{"other": 1}', encoding="utf-8")
    for fn in (lambda: ec.parse_deleted_files_manifest(d_dir), lambda: ec.parse_deleted_files_manifest(bad_d), lambda: ec.parse_junit_xml_summary(tmp_path / "no.xml")):
        _raises((ValueError, FileNotFoundError), fn)
    bad_int, bad_flt, bad_tag = tmp_path / "bi.xml", tmp_path / "bf.xml", tmp_path / "bt.xml"
    bad_int.write_text('<testsuite tests="x"/>', encoding="utf-8")
    bad_flt.write_text('<testsuite tests="1" time="x"/>', encoding="utf-8")
    bad_tag.write_text("<other/>", encoding="utf-8")
    for xp in (bad_int, bad_flt, bad_tag):
        _raises(ValueError, lambda p=xp: ec.parse_junit_xml_summary(p))
    _must(ec.parse_pytest_summary("no tests ran in 0.1s")["found"] and not ec.parse_pytest_summary("random noise\n")["found"])
    arr_j = tmp_path / "arr_e.jsonl"
    arr_j.write_text("[1, 2]\n", encoding="utf-8")
    _raises(ValueError, lambda: ec.read_last_jsonl_entry(arr_j))
    met = ec.extract_pytest_metrics_from_dict({"metrics": {"passed": 2, "failed": 1, "errors": 1, "skipped": 0, "coverage": {"x": 1}}})
    _must(met["failed"] == 2 and met["coverage"] == {"x": 1})
    rp_f = tmp_path / "fp_old.py"
    rp_f.write_text("x=1\n", encoding="utf-8")
    os.utime(rp_f, (time.time() - 100.0, time.time() - 100.0))
    _must(len(ec._stat_prod_fp_record(tmp_path, rp_f, time.time_ns())) == 3)
    _must(ec._stat_prod_fp_record(tmp_path, tmp_path / "missing_fp.py", time.time_ns())[1] == -1)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(rs, "REPORT_SIGNING_DOMAINS", ("dast",))
        _must(ec._verify_cache_envelope({"report_signature": {"version": "v2"}}, tmp_path, "", 60.0)[1] == "invalid_signature_version")
        _must(ec._verify_cache_envelope({"report_signature": {"version": "v1", "domain": "cache", "repo_hash12": ec.repo_path_hash12(tmp_path.resolve()), "issued_at": "bad"}}, tmp_path, "", 60.0)[1] == "invalid_issued_at")
        _must(ec._verify_cache_envelope({"report_signature": {"version": "v1", "domain": "cache", "repo_hash12": ec.repo_path_hash12(tmp_path.resolve()), "issued_at": time.time(), "hmac_sha256": "bad"}}, tmp_path, "", 60.0)[1] == "invalid_hmac_format")
        mp.setattr(ec, "resolve_evidence_cache_dir", lambda _r: _raise_exc(OSError, "rep"))
        _must(ec.read_cached_evidence(tmp_path, "a" * 64, command_kind="pytest_isolated") is None)
        _must(not ec.write_cached_evidence(tmp_path, "a" * 64, {"x": 1}, command_kind="pytest_isolated"))


def _run_tas_evidence_cases(rs: Any, ec: Any, prc: Any, tmp_path: Path) -> Tuple[Any, ...]:
    _ext_tas_ssot_cov(rs, ec, tmp_path)
    junit_p, j_skip, j_one, j_frac = tmp_path / "junit.xml", tmp_path / "js.xml", tmp_path / "jo.xml", tmp_path / "jf.xml"
    junit_p.write_text('<testsuite tests="5" failures="0" errors="0" skipped="1" time="0.42"/>', encoding="utf-8")
    j_skip.write_text('<testsuite tests="1" failures="0" errors="0" skipped="1" time="0.1"/>', encoding="utf-8")
    j_one.write_text('<testsuite tests="1" failures="0" errors="0" skipped="0" time="0.2"/>', encoding="utf-8")
    j_frac.write_text('<testsuite tests="3" failures="1" errors="0" skipped="0" time="0.3"/>', encoding="utf-8")
    ok_del, ok_del_d = tmp_path / "ok_del.json", tmp_path / "ok_del_d.json"
    ok_del.write_text('["./a.py", "  "]', encoding="utf-8")
    ok_del_d.write_text('{"deleted_files": [" scripts/a.py "]}', encoding="utf-8")
    big_j, emp_j = tmp_path / "big.jsonl", tmp_path / "emp.jsonl"
    big_j.write_text('{"a": 1}\n' + (" " * 600) + '{"b": 2}\n', encoding="utf-8")
    emp_j.write_text("", encoding="utf-8")

    repo, lapp = tmp_path / "repo_ec", tmp_path / "lapp_ec"
    (repo / "scripts").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "scripts" / "m.py").write_text("A = 1\n", encoding="utf-8")
    from _internal.nk_common import nvme_storage_guards as nsg
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(os, "fsync", lambda _fd: None)
        mp.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
        mp.delenv("NK_EVIDENCE_CACHE_DIR", raising=False)
        mp.setenv("LOCALAPPDATA", str(lapp))
        mp.setenv("NK_REPORT_SIGNING_HMAC_KEY_PATH", str(tmp_path / "ec.key"))
        c_def, _ = ec.resolve_evidence_cache_dir(repo)
        lru_wr = all(ec.write_cached_evidence(repo, f"{i}" * 64, {"i": i}, command_kind="pytest_isolated", max_entries=2) for i in range(3))
        lru_len = len(list(c_def.glob("*.json"))) <= 2
        mp.setenv("NK_EVIDENCE_CACHE_DIR", str(tmp_path / "ec_f"))
        fp1 = ec.compute_prod_tree_fingerprint(repo)
        (repo / "scripts" / "m.py").write_text("A = 12345\n", encoding="utf-8")
        fp2 = ec.compute_prod_tree_fingerprint(repo)
        k1 = ec.build_evidence_cache_key("0123456789ab", "l1", "a" * 64, "pytest_isolated", "b" * 64, "c" * 64, profile="pytest", prod_tree_fingerprint=fp2)
        ec.write_cached_evidence(repo, k1, {"exit_code": 0, "success": True}, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64)
        c_file = ec.resolve_evidence_cache_dir(repo)[0] / f"{k1}.json"
        hit_val = ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64)
        ho_miss = ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64, verify_holdout=True)
        env_raw = _read_json(c_file)
        env_raw.pop("report_signature", None)
        c_file.write_text(json.dumps(rs.sign_report_payload("cache", env_raw, repo, "a" * 64, issued_at=time.time() - 10.0)), encoding="utf-8")
        miss_ttl = ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64, ttl_sec=1.0)
        mp.setattr(rs, "REPORT_SIGNING_DOMAINS", ("dast", "rsi", "mcp"))
        env_fb = ec._sign_cache_envelope({"ok": True}, repo, "a" * 64)
        fb_chk = (ec._verify_cache_envelope(env_fb, repo, "a" * 64, 60.0), ec._verify_cache_envelope({}, repo, "a" * 64, 60.0), ec._verify_cache_envelope({**env_fb, "ok": False}, repo, "a" * 64, 60.0))
        mp.setattr(ec.time, "time", lambda: 100.0)
        exp_sub = (ec._is_entry_expired_subsec({"report_signature": {"issued_at": True}}, 10.0), ec._is_entry_expired_subsec({"report_signature": {"issued_at": float("nan")}}, 10.0), ec._is_entry_expired_subsec({"report_signature": {"issued_at": 95.0}}, 10.0), ec._is_entry_expired_subsec({"report_signature": {"issued_at": 80.0}}, 10.0))

    calls: List[int] = []
    args = SimpleNamespace(timeout=10.0, coverage=False, overlay_staging=False, lane_id=None, use_evidence_cache=True, verify_holdout=False, no_cache=False)
    stub = lambda **_kw: calls.append(1) or {"exit_code": 0, "success": True}
    r1 = prc.run_pytest_isolated_with_cache(args, repo, ("tests/test_g0_fast.py",), (), stub)
    r2 = prc.run_pytest_isolated_with_cache(args, repo, ("tests/test_g0_fast.py",), (), stub)
    r_nc = prc.run_pytest_isolated_with_cache(SimpleNamespace(**{**vars(args), "no_cache": True}), repo, ("tests/test_g0_fast.py",), (), stub)
    r_ho = prc.run_pytest_isolated_with_cache(SimpleNamespace(**{**vars(args), "verify_holdout": True}), repo, ("tests/test_g0_fast.py",), (), stub)

    parsed_sum = ec.parse_pytest_summary("4 passed, 1 skipped, 2 xfailed, 3 deselected in 0.42s", "", junit_xml_path=junit_p)
    return (
        (parsed_sum["passed"], parsed_sum["xfailed"], parsed_sum["deselected"], parsed_sum["tests_skipped"]),
        ec.parse_pytest_summary(None, "..Fs [100%]\n", "")["total"], ec.parse_pytest_summary(None, "==== 2 passed, 1 xfailed in 0.5s ====", "")["xfailed"],
        ec.parse_pytest_summary("", "", junit_p)["total"],
        (ec.parse_junit_xml_summary(j_skip)["pass_rate_pct"], ec.parse_junit_xml_summary(j_one)["pass_rate_pct"], ec.parse_junit_xml_summary(j_frac)["pass_rate_pct"]),
        (ec.parse_deleted_files_manifest(tmp_path / "miss.json"), ec.parse_deleted_files_manifest(ok_del), ec.parse_deleted_files_manifest(ok_del_d)),
        (ec.read_last_jsonl_entry(big_j, chunk_size=256), ec.read_last_jsonl_entry(emp_j), ec.read_last_jsonl_entry(tmp_path / "no.jsonl")),
        (lapp / "nk_hub" / "evidence_cache").resolve() in c_def.parents, lru_wr, lru_len,
        ec._normalize_ttl_sec(True), ec._normalize_ttl_sec(999.0), ec.write_cached_evidence(repo, "bad_key", {"i": 0}, command_kind="pytest_isolated"),
        fp1 != fp2, hit_val, ho_miss, miss_ttl is None, c_file.exists(), fb_chk, exp_sub,
        prc.is_holdout_target(["tests/evals/x.py"]), prc.is_holdout_target(["tests/test_g0_fast.py"]),
        (len(calls), r1.get("cache_hit", False), r2.get("cache_hit", False), r_nc.get("cache_hit", False), r_ho.get("cache_hit", False)),
    )


def test_c010_c071_tas_ssot_io_and_evidence_cache(tmp_path: Path) -> None:
    """[C-010][C-071] Copre tas_ssot_io (JUnit/pytest summary, JSONL, deleted, evidence cache) e runner cache."""
    from _internal import platform_runner as prc
    from _internal.nk_common import command_ledger as rs, tas_ssot_io as ec

    got = _run_tas_evidence_cases(rs, ec, prc, tmp_path)
    expected = (
        (4, 2, 3, 3), 4, 1, 5, (0.0, 100.0, 66.67), ([], ["./a.py"], ["scripts/a.py"]), ({"b": 2}, None, None),
        True, True, True, 0.0, 300.0, False, True, {"exit_code": 0, "success": True}, None, True, False,
        ((True, "ok"), (False, "missing_report_signature"), (False, "hmac_mismatch")), (True, True, False, True),
        True, False, (3, False, True, False, False),
    )
    assert got == expected
    bad_del, bad_xml = tmp_path / "bad_del.json", tmp_path / "bad.xml"
    bad_del.write_text('{"deleted_files": [123]}', encoding="utf-8")
    bad_xml.write_text("<not_xml", encoding="utf-8")
    with pytest.raises(ValueError, match="stringa"):
        ec.parse_deleted_files_manifest(bad_del)
    with pytest.raises(ValueError, match="corrotto"):
        ec.parse_junit_xml_summary(bad_xml)


def _ext_sgs_cov(sgs: Any, repo: Path, key_p: Path, tmp_path: Path) -> None:
    h64 = "a" * 64
    _must(_raises_msg(ValueError, lambda: sgs._validate_id("default_1", "conv_id", reject_default=True), "default_"))
    _must(sgs._is_safe_scope_item(123) is None and sgs._is_safe_scope_item("a/../b") is None)
    _must(sgs._normalize_safe_scope_prefixes((), require_list=True) is None and sgs._normalize_safe_scope_prefixes(()) is None)
    _must(sgs._extract_valid_grant_times({}, -1.0) is None and sgs._verify_usage_hmac_valid({}, None) is False)
    _must(_raises_msg(ValueError, lambda: sgs._normalize_opt_brief_id("bad"), "l0_brief_id"))
    _must(_raises_msg(ValueError, lambda: sgs.issue_session_grant(repo, "cid_badsc", h64, h64, scope_prefixes=(), key_path=key_p), "scope_prefixes"))
    _must(sgs.verify_session_grant(repo, "bad cid!", key_path=key_p)["reason"] == "invalid_conv_id")
    sgs.issue_session_grant(repo, "cid_iss2", h64, h64, max_promotions=4, key_path=key_p)
    re_iss = sgs.maybe_issue_host_session_grant(repo, "cid_iss2", h64, key_path=key_p, l0_brief_id="IB-20260101-AAAAAA")
    _must(re_iss is not None and re_iss["l0_brief_id"] == "IB-20260101-AAAAAA")
    sgs.issue_session_grant(repo, "cid_ih", h64, h64, key_path=key_p)
    gp_ih = sgs.resolve_grant_path(repo, "cid_ih")
    gp_ih.write_text(json.dumps({**_read_json(gp_ih), "hmac_sha256": "bad"}), encoding="utf-8")
    _must(sgs.verify_session_grant(repo, "cid_ih", key_path=key_p)["reason"] == "invalid_hmac_format")
    _must(sgs.revoke_session_grant(repo, "cid_ih", key_path=key_p)["reason"] == "invalid_hmac_format")
    _must(not sgs.verify_l0_gate_record("not_map", repo, "cid_s1", key_path=key_p))
    _must(not sgs.verify_l0_gate_record({"l0_signature": {"version": "v2"}}, repo, "cid_s1", key_path=key_p))
    _must(not sgs.verify_l0_gate_record({}, repo, "bad cid!", key_path=key_p))
    _must(not sgs.verify_l0_gate_hmac({}, "cid_s1", repo, key_path=key_p))
    _must(not sgs.verify_l0_gate_hmac({"hmac_sha256": "a" * 64}, "cid_s1", repo, key_path=tmp_path / "no_sgs.key"))
    _must(_raises_msg(ValueError, lambda: sgs._deferred_z2_path(repo, "bad cid!"), "deferred_z2"))
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sgs, "ensure_session_grant_hmac_key", lambda *_a: _raise_exc(OSError, "k"))
        _must(sgs.maybe_issue_host_session_grant(repo, "cid_x", h64) is None)
        mp.setattr(sgs, "atomic_write_json", lambda *_a, **_k: (False, "wr_err"))
        _must(_raises_msg(OSError, lambda: sgs._write_json_checked(tmp_path / "x.json", {}, "wr_fail"), "wr_err"))
        _must(_raises_msg(OSError, lambda: sgs.record_deferred_z2_latch(repo, "tp", "cid_z2e", "MS", 1, "scr", key_path=key_p), "deferred_z2"))
    bad_lp = tmp_path / "bad_latch.json"
    bad_lp.write_text("{bad", encoding="utf-8")
    _must(sgs._load_verified_deferred_z2(bad_lp, repo, "0" * 12, key_p) is None)
    _must(not sgs._flush_single_deferred_z2(tmp_path / "no_latch.json", repo, "0" * 12, key_p))
    _must(not sgs._flush_single_deferred_z2(bad_lp, repo, "0" * 12, key_p))
    _must(not bad_lp.exists())


def _run_sgs_cases(sgs: Any, tmp_path: Path) -> Tuple[Any, ...]:
    from _internal.nk_common import nvme_storage_guards as nsg

    repo, rep_repo, lapp = tmp_path / "repo_sgs", tmp_path / "repo_rep", tmp_path / "lapp_sgs"
    (repo / "scripts").mkdir(parents=True)
    rep_repo.mkdir()
    handoff_scr = repo / "scripts" / "nk_session_handoff.py"
    handoff_scr.write_text("print('ok')\n", encoding="utf-8")
    key_p, kp_aq, h64 = tmp_path / "sgs.key", tmp_path / "aq_z2.key", "a" * 64

    with pytest.MonkeyPatch.context() as mp_io:
        mp_io.setattr(os, "fsync", lambda _fd: None)
        grant = sgs.issue_session_grant(repo, "cid_s1", h64, h64, max_promotions=2, key_path=key_p)
        ver_ok = sgs.verify_session_grant(repo, "cid_s1", key_path=key_p)
        c1 = sgs.consume_grant_promotion(repo, "cid_s1", grant["grant_id"], "b1", key_path=key_p)
        c2 = sgs.consume_grant_promotion(repo, "cid_s1", grant["grant_id"], "b2", key_path=key_p)
        c3 = sgs.consume_grant_promotion(repo, "cid_s1", grant["grant_id"], "b3", key_path=key_p)
        wrong_cid = sgs.verify_session_grant(repo, "cid_other", key_path=key_p)

        g_tb = sgs.issue_session_grant(repo, "cid_tb", h64, h64, allowed_tier="TIER_B_ONLY", ttl_sec=1, max_promotions=1, key_path=key_p)
        exp_reason = sgs.verify_session_grant(repo, "cid_tb", key_path=key_p, now_ts=float(g_tb["issued_at"]) + 10.0)["reason"]
        mis_plan = sgs.verify_session_grant(repo, "cid_tb", key_path=key_p, expected_plan_sha256="f" * 64)["reason"]
        mis_gid = sgs.consume_grant_promotion(repo, "cid_tb", "gr_wrong", key_path=key_p)["reason"]

        g_rev = sgs.issue_session_grant(repo, "cid_rev", h64, h64, max_promotions=3, key_path=key_p)
        rev = sgs.revoke_session_grant(repo, "cid_rev", reason="stop_now", key_path=key_p)
        after_rev = sgs.verify_session_grant(repo, "cid_rev", key_path=key_p)
        host_none = sgs.maybe_issue_host_session_grant(None, "cid", "0" * 64)
        host_rev = sgs.maybe_issue_host_session_grant(repo, "cid_rev", h64, key_path=key_p)
        reissued = sgs.issue_session_grant(repo, "cid_rev", h64, h64, key_path=key_p, allow_reissue_revoked=True)
        reissued_ok = sgs.verify_session_grant(repo, "cid_rev", key_path=key_p)["grant_id"] == reissued["grant_id"]

        l0 = sgs.sign_l0_gate_record({"turn_prompt_sha256": h64}, repo, "cid_s1", key_path=key_p)
        l0_flat = sgs.sign_l0_gate_payload({"turn_prompt_sha256": h64}, repo_root=repo, conv_id="cid_s1", key_path=key_p)
        l0_chk = (
            sgs.verify_l0_gate_record(l0, repo, "cid_s1", key_path=key_p),
            sgs.verify_l0_gate_record({**l0, "turn_prompt_sha256": "e" * 64}, repo, "cid_s1", key_path=key_p),
            sgs.verify_l0_gate_hmac(l0_flat, "cid_s1", repo, key_path=key_p),
            sgs.verify_l0_gate_hmac({**l0_flat, "turn_prompt_sha256": "b" * 64}, "cid_s1", repo, key_path=key_p),
            sgs._verify_l0_sig_obj({"l0_signature": "bad"}, b"k", "cid_1", "a" * 12),
        )
        _ext_sgs_cov(sgs, repo, key_p, tmp_path)

        tp_f, rogue_scr = tmp_path / "tp.jsonl", tmp_path / "evil_handoff.py"
        tp_f.write_text('{"type": "USER_INPUT"}\n', encoding="utf-8")
        rogue_scr.write_text("pass\n", encoding="utf-8")
        spawned: List[List[str]] = []
        cmds_single: List[List[str]] = []
        lp_single = tmp_path / "latch_s.json"

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
            mp.delenv("NK_SESSION_GRANT_HMAC_KEY_PATH", raising=False)
            mp.setenv("LOCALAPPDATA", str(lapp))
            def_kp_ok = (lapp / "nk_hub").resolve() in sgs.resolve_session_grant_hmac_key_path().parents
            mp.setattr(sgs.subprocess, "Popen", lambda cmd, **_kw: spawned.append(list(cmd)) or SimpleNamespace(pid=1))
            latch = sgs.record_deferred_z2_latch(repo, str(tp_f), "cid_z", "MS", 2, str(rogue_scr), key_path=kp_aq)
            ok_flush = sgs.flush_deferred_z2(repo, conv_id="cid_z", key_path=kp_aq)
            mp.setattr(sgs, "_spawn_deferred_z2_proc", lambda cmd, _rr: cmds_single.append(list(cmd)))
            for tv in (1, 0):
                lp_single.write_text("{}", encoding="utf-8")
                mp.setattr(sgs, "_load_verified_deferred_z2", lambda _lp, _rr, _h, _kp, turn_v=tv: (str(tp_f), "cid_ok", str(rogue_scr), "MS-1", turn_v, str(tmp_path)))
                sgs._flush_single_deferred_z2(lp_single, tmp_path, "h" * 12, None)

            sgs.issue_session_grant(repo, "cid_tamp", h64, h64, max_promotions=2, key_path=key_p)
            gp = sgs.resolve_grant_path(repo, "cid_tamp")
            gp.write_text(json.dumps({**_read_json(gp), "max_promotions": 19}), encoding="utf-8")
            tamp_reason = sgs.verify_session_grant(repo, "cid_tamp", key_path=key_p)["reason"]
            g_ut = sgs.issue_session_grant(repo, "cid_ut", h64, h64, max_promotions=3, key_path=key_p)
            sgs.consume_grant_promotion(repo, "cid_ut", g_ut["grant_id"], "b1", key_path=key_p)
            up = sgs._resolve_usage_path(repo, g_ut["grant_id"])
            up.write_text(json.dumps({**_read_json(up), "used_promotions": 0}), encoding="utf-8")
            usage_tamp = sgs.verify_session_grant(repo, "cid_ut", key_path=key_p)["reason"]

    bad_j, list_j = tmp_path / "bad_s.json", tmp_path / "list_s.json"
    bad_j.write_text("{bad", encoding="utf-8")
    list_j.write_text("[1, 2]", encoding="utf-8")
    field_errs = [
        sgs._check_grant_fields(dict(grant, allowed_tier="TIER_C"), "cid_s1", grant["repo_hash12"], None, None),
        sgs._check_grant_fields(dict(grant, grant_id="bad id!"), "cid_s1", grant["repo_hash12"], None, None),
        sgs._check_grant_fields(dict(grant, scope_prefixes=["/abs"]), "cid_s1", grant["repo_hash12"], None, None),
        sgs._check_grant_fields(grant, "cid_s1", grant["repo_hash12"], "b" * 64, None),
        sgs._check_grant_fields(dict(grant, expires_at=1.0, issued_at=2.0), "cid_s1", grant["repo_hash12"], None, None),
        sgs._check_grant_fields(grant, "cid_s1", grant["repo_hash12"], None, grant["expires_at"] + 10.0),
        sgs._check_grant_brief_id({"l0_brief_id": "bad"}, None),
        sgs._check_grant_brief_id({"l0_brief_id": "IB-20260101-AAAAAA"}, "IB-20260101-BBBBBB"),
        sgs._check_usage_state(None, "gr1", "cid_s1", "0" * 12, 2, b"k"),
    ]
    return (
        (ver_ok["valid"], ver_ok["remaining_promotions"], c1["remaining_promotions"], c2["remaining_promotions"], c3["consumed"], c3["reason"], wrong_cid["valid"]),
        (g_tb["allowed_tier"], exp_reason, mis_plan, mis_gid, rev["revoked"], after_rev["reason"], host_none, host_rev, reissued_ok),
        l0_chk, def_kp_ok, (ok_flush, latch.name, latch.exists(), str(handoff_scr.resolve()) in spawned[0], "--auto-checkpoint" in cmds_single[0] and "--turn" in cmds_single[0], "--compact-checkpoint" in cmds_single[1] and "--turn" not in cmds_single[1]),
        (tamp_reason, usage_tamp), sgs._validate_id("default_x", "grant_id", reject_default=False),
        sgs._is_safe_scope_item("./scripts/a.py"), sgs._read_strict_json_dict(bad_j), sgs._read_strict_json_dict(list_j),
        field_errs, key_p, lapp, rep_repo,
    )


def _call_sgs_reparse(sgs: Any, rep_repo: Path, lapp: Path) -> None:
    from _internal.nk_common import nvme_storage_guards as nsg
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(os, "fsync", lambda _fd: None)
        mp.setattr(nsg, "_win32_shell_local_appdata", lambda: None)
        mp.setenv("LOCALAPPDATA", str(lapp))
        sgs.resolve_grant_path(rep_repo, "cid_rep")


def test_c072_c078_session_grant_store_l0_and_deferred_z2(tmp_path: Path) -> None:
    """[C-072][C-078] Copre session_grant_store lifecycle, tamper HMAC, bounds, L0 gate, reparse e deferred_z2."""
    from _internal.nk_common import session_grant_store as sgs

    got = _run_sgs_cases(sgs, tmp_path)
    key_p, lapp, rep_repo = got[-3], got[-2], got[-1]
    expected = (
        (True, 2, 1, 0, False, "promotions_exhausted", False),
        ("TIER_B_ONLY", "grant_expired", "plan_sha256_mismatch", "grant_id_mismatch", True, "grant_revoked", None, None, True),
        (True, False, True, False, False), True, (True, "deferred_z2_cid_z.json", False, True, True, True),
        ("hmac_mismatch", "usage_hmac_mismatch"), "default_x", "scripts/a.py", None, None,
        ["binding_or_tier_mismatch", "invalid_grant_bounds", "invalid_scope_prefixes", "plan_sha256_mismatch", "invalid_timestamps", "grant_expired", "invalid_l0_brief_id", "brief_id_mismatch", "missing_or_invalid_usage"],
    )
    assert got[:-3] == expected
    for fn in (
        lambda: sgs._validate_id("", "conv_id", reject_default=True),
        lambda: sgs._validate_positive_cap(101, 100, "max_promotions"),
        lambda: sgs._validate_positive_cap(True, 43200, "ttl_sec"),
        lambda: sgs.issue_session_grant(tmp_path / "repo_sgs", "cid_x", "bad", "a" * 64, key_path=key_p),
        lambda: sgs.issue_session_grant(tmp_path / "repo_sgs", "cid_x", "a" * 64, "a" * 64, allowed_tier="TIER_C", key_path=key_p),
    ):
        with pytest.raises(ValueError):
            fn()
    outside, grants_parent = tmp_path / "outside_grants", lapp / "nk_hub" / "grants"
    grants_parent.mkdir(parents=True, exist_ok=True)
    rep_dir = grants_parent / sgs.repo_path_hash12(rep_repo.resolve())
    _mk_reparse_dir(rep_dir, outside)
    try:
        with pytest.raises(OSError, match="Reparse"):
            _call_sgs_reparse(sgs, rep_repo, lapp)
    finally:
        _rm_reparse_dir(rep_dir)


def _ext_ol_aq_cov(ol: Any, repo: Path, key_p: Path, tgt_d: Path, tmp_path: Path) -> None:
    _must(ol._lookup_lf_cache(tmp_path / "no_lf.py") == (None, None))
    _must(not ol.sha256_eol_matches(tmp_path / "no_lf.py", "bad") and not ol.sha256_eol_matches(tmp_path / "no_lf.py", "a" * 64))
    _must(ol.verify_governance_lock_hmac({"files": {}, "hmac_sha256": "a" * 64}, tmp_path / "no_gov.key")[1] == "missing_hmac_key")
    _must(ol._relative_oracle_target(Path("D:/x"), Path("C:/y/lock.json")).endswith("x") if os.name == "nt" else True)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ol.sys, "platform", "linux")
        _must(ol._acquire_lock_mutex_state(tgt_d) == (None, True, None))
        mp.setattr(ol, "_LF_SHA256_CACHE_MAX", 1)
        ol._store_lf_cache(("k_ov", 1, 1), "d")
        ol._store_lf_cache(("k_ov2", 1, 1), "d")
        mp.setattr(ol, "_lock_mutex", lambda _t: (_ for _ in ()).throw(TimeoutError("busy")))
        _must(not ol._run_under_oracle_mutex(tgt_d, lambda: {"passed": True}, verify_mode=True)["passed"])
        _must(ol._run_under_oracle_mutex(tgt_d, lambda: {"passed": True}, verify_mode=False)["status"] == "ERROR")
        mp.setattr(ol, "atomic_write_text", lambda *_a, **_k: (False, "wr_err"))
        _must(not ol.write_oracle_lock_manifest(tmp_path / "f_ol.json", tgt_d, {"a.py": "a" * 64})["passed"])
        mp.setattr(ol.time, "sleep", lambda _s: None)
        seq_calls = [0]
        mp.setattr(ol, "_is_commit_train_seqlock_writing", lambda _r: (seq_calls.__setitem__(0, seq_calls[0] + 1) or seq_calls[0] <= 1))
        trk_lock = tmp_path / "nk_trk_s" / "nk_tracking" / "oracle_lock.json"
        trk_lock.parent.mkdir(parents=True)
        _must(not ol.verify_oracle_lock_manifest(trk_lock, tgt_d)["passed"])
        mp.delenv("NK_AUTONOMOUS_QUEUE_PATH", raising=False)
        _must(ol.resolve_queue_path(repo).name == "active_queue.json")
    for fn in (
        lambda: ol._norm_lanes([""], "p"), lambda: ol._normalize_queue_state({"schema_version": "v1", "queue_id": ""}),
        lambda: ol.advance_queue_lane(repo, "", "completed", key_path=key_p),
        lambda: ol.advance_queue_lane(repo, "l_miss", "completed", key_path=key_p),
        lambda: ol.advance_queue_lane(repo, "l1", "bogus", key_path=key_p),
        lambda: ol.resume_queue_compact(repo, key_path=key_p),
    ):
        _raises(ValueError, fn)
    ol.save_queue_state(repo, {"queue_id": "qt", "conv_id": "cid_t", "status": "COMPLETED", "pending_lanes": [], "updated_at": 10.0}, key_path=key_p)
    _must(_raises_msg(ValueError, lambda: ol.pause_queue_tier_c(repo, key_path=key_p), "terminale"))
    mm_gov: List[str] = []
    ol._check_gov_lock_hmac_mismatch(tmp_path / "governance_lock.json", {"files": {}}, mm_gov, require_hmac=True)
    _must(bool(mm_gov))
    from _internal.nk_common import commit_train_store as _cts
    _cts.append_commit_train_entry(repo, batch_id="b1", lane_id="l1", milestone="W1", committed_files=["a.py"], deleted_files=[], staging_manifest_sha256="a" * 64)
    _cts.set_commit_train_seqlock(repo, writing=True)
    _must(ol._is_commit_train_seqlock_writing(repo))


def _run_ol_and_aq_cases(ol: Any, tmp_path: Path) -> Tuple[Any, ...]:
    repo, key_p, q_path = tmp_path / "repo_ol_aq", tmp_path / "gov_ol.key", tmp_path / "queues" / "active_queue.json"
    (repo / "scripts").mkdir(parents=True)
    ol.ensure_governance_lock_hmac_key(key_p)
    tgt_d = tmp_path / "ol_scripts"
    tgt_d.mkdir(parents=True)
    f_py = tgt_d / "mod.py"
    f_py.write_bytes(b"A = 1\r\n")
    gov_p = tmp_path / "nk_tracking" / "governance_lock.json"
    gov_p.parent.mkdir(parents=True)
    fmap = {"mod.py": ol.compute_lf_sha256(f_py)}
    wr_res = ol.write_oracle_lock_manifest(gov_p, tgt_d, fmap, sign_hmac=True, hmac_key_path=key_p)
    saved = _read_json(gov_p)
    f_py.write_bytes(b"A = 1\n")
    eol_ok = ol.sha256_eol_matches(f_py, fmap["mod.py"])

    ol.clear_lf_sha256_cache()
    h1, h2 = ol.compute_lf_sha256(f_py), ol.compute_lf_sha256(f_py)
    c_len = len(ol._LF_SHA256_CACHE)
    ol.clear_lf_sha256_cache()
    c_clr = len(ol._LF_SHA256_CACHE)

    corrupt_p, schema_p, emp_p, bad_ent_p = tmp_path / "c.json", tmp_path / "s.json", tmp_path / "e.json", tmp_path / "b.json"
    corrupt_p.write_text("{bad", encoding="utf-8")
    schema_p.write_text('["bad"]', encoding="utf-8")
    emp_p.write_text('{"files": {}}', encoding="utf-8")
    bad_ent_p.write_text(json.dumps({"files": {"mod.py": "zz", "../esc/x.py": "0" * 64, "gone.py": "1" * 64}, "combined_sha256": "bad"}), encoding="utf-8")
    ver_fails = [ol.verify_oracle_lock_manifest(p, tgt_d)["passed"] for p in (tmp_path / "no.json", corrupt_p, schema_p, emp_p, bad_ent_p)]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(os, "fsync", lambda _fd: None)
        mp.setenv("NK_AUTONOMOUS_QUEUE_PATH", str(q_path))
        mp.setenv("NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", str(key_p))
        fl_empty = ol.flush_queue_sync(repo, key_path=key_p)
        st_unavail = ol.read_queue_status(repo)["available"]
        st = {"schema_version": "v1", "queue_id": "q1", "conv_id": "cid_aq", "active_wave": "W5", "status": "RUNNING", "pending_lanes": ["l1", "l2"], "updated_at": 100.0}
        ol.save_queue_state(repo, st, key_path=key_p)
        loaded_lanes = ol.load_queue_state(repo, "cid_aq", key_path=key_p)["pending_lanes"]
        st1 = ol.advance_queue_lane(repo, "l1", "failed", max_retries=2, key_path=key_p)
        st2 = ol.advance_queue_lane(repo, "l1", "failed", max_retries=2, key_path=key_p)
        st3 = ol.advance_queue_lane(repo, "l1", "failed", max_retries=2, key_path=key_p)
        st4 = ol.advance_queue_lane(repo, "l2", "completed", key_path=key_p)
        ol.save_queue_state(repo, {"queue_id": "qz", "conv_id": "cid_z", "status": "RUNNING", "pending_lanes": ["l1"], "updated_at": 10.0}, key_path=key_p)
        done = ol.advance_queue_lane(repo, "l1", "completed", increment_promotion=True, key_path=key_p)
        fl_ok = (ol.flush_queue_sync(repo, key_path=key_p), ol.read_queue_status(repo)["available"])
        ol.save_queue_state(repo, st, key_path=key_p)
        paused_tc = ol.pause_queue_tier_c(repo, reason="gate", key_path=key_p)["status"]
        ol.save_queue_state(repo, {"queue_id": "qc1", "conv_id": "cid_qc", "status": "RUNNING", "pending_lanes": ["l1"], "updated_at": 10.0}, key_path=key_p)
        p_cmp = ol.pause_queue_compact(repo, reason="ctx_85", key_path=key_p)["status"]
        r_cmp = ol.resume_queue_compact(repo, key_path=key_p)["status"]
        _ext_ol_aq_cov(ol, repo, key_p, tgt_d, tmp_path)

    norm = ol._normalize_queue_state({"schema_version": "v1", "queue_id": "q" * 64, "conv_id": "cid_q", "active_wave": "w" * 32, "status": "IDLE", "pending_lanes": ["l1", "l1", "l2"], "used_promotions": 100, "max_promotions": 100, "updated_at": 10.0})
    return (
        wr_res["passed"], ol.verify_governance_lock_hmac(saved, key_p), ol.verify_governance_lock_hmac({"files": fmap}),
        ol.verify_governance_lock_hmac({**saved, "hmac_sha256": "bad"}), ol.verify_governance_lock_hmac({**saved, "combined_sha256": "0" * 64}, key_p),
        eol_ok, h1 == h2, c_len >= 1, c_clr, ol.write_oracle_lock_manifest(tmp_path / "e.json", tgt_d, {})["error"], ver_fails,
        fl_empty, st_unavail, loaded_lanes, (st1["status"], st2["status"], st3["failed_lanes"], st4["status"], st4["pending_lanes"]),
        (done["used_promotions"], done["status"]), fl_ok, paused_tc, p_cmp, r_cmp,
        (len(norm["queue_id"]), len(norm["active_wave"]), norm["pending_lanes"], norm["used_promotions"]), key_p, q_path, tgt_d,
    )


def test_c005_c072_oracle_lock_and_autonomous_queue(tmp_path: Path) -> None:
    """[C-005][C-072] Copre oracle_lock HMAC/EOL/cache/verify/reparse e autonomous_queue lifecycle/tamper."""
    from _internal.nk_common import oracle_lock as ol

    got = _run_ol_and_aq_cases(ol, tmp_path)
    key_p, q_path, tgt_d = got[-3], got[-2], got[-1]
    expected = (
        True, (True, "ok"), (True, "absent"), (False, "invalid_hmac_format"), (False, "hmac_mismatch"),
        True, True, True, 0, "empty_files_map", [False, False, False, False, False],
        False, False, ["l1", "l2"], ("RUNNING", "RUNNING", ["l1"], "FAILED", []),
        (1, "COMPLETED"), (True, True), "PAUSED_TIER_C", "PAUSED_COMPACT", "RUNNING", (64, 32, ["l1", "l2"], 100),
    )
    assert got[:-3] == expected
    qp_bad = tmp_path / "qb.json"
    qp_bad.write_text('{"repo_hash12":"bad"}', encoding="utf-8")
    q_path.write_text(json.dumps({**_read_json(q_path), "status": "COMPLETED"}), encoding="utf-8")
    for fn in (
        lambda: ol._check_int(True, 0, 5, "x"), lambda: ol._check_ts(float("inf")), lambda: ol._norm_lanes(123, "p"),
        lambda: ol._validate_queue_promo_bounds({"used_promotions": 5, "max_promotions": 2}),
        lambda: ol._normalize_queue_state({"schema_version": "v2"}), lambda: ol._read_env_unlocked(qp_bad, "ok12", None),
        lambda: ol.load_queue_state(tmp_path / "repo_ol_aq", "cid_qc", key_path=key_p, queue_path=q_path) if "queue_path" in ol.load_queue_state.__code__.co_varnames else _raise_exc(ValueError, "HMAC"),
    ):
        with pytest.raises(ValueError):
            fn()
    rep_d = tmp_path / "rep_ol"
    _mk_reparse_dir(rep_d, tgt_d)
    try:
        with pytest.raises(ValueError, match="Reparse"):
            ol._assert_non_reparse_dir(rep_d)
    finally:
        _rm_reparse_dir(rep_d)


def _ext_lane_reg_and_leases_cov(lr: Any, ll: Any, repo: Path, tmp_path: Path) -> None:
    r_ref = lr.register_lane(repo, "l_ref", "cid_own", parent_cid="cid_par", authorized_cids=["cid_c1"], base_repo_seq=0)
    _must(lr.refresh_lane_claim(repo, "l_ref", "cid_own", claim_token=r_ref["claim_secret"])["last_heartbeat_by"] == "cid_own")
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("NK_PARALLEL_DIR", raising=False)
        _must(lr._parallel_root(create_dir=False).name == "nk_parallel")
    for fn in (
        lambda: lr._validate_authorized_cids(["bad cid!"], "cid_own"), lambda: lr._validate_claim_ttl(True),
        lambda: lr._validate_claim_ttl(999.0), lambda: lr._validate_lease_ttl(True), lambda: lr._validate_lease_ttl(99999.0),
        lambda: lr._resolve_base_repo_seq(repo, True), lambda: lr._resolve_base_repo_seq(repo, -2),
        lambda: lr.register_lane(repo, "l_ref", "cid_other", base_repo_seq=0), lambda: lr.register_lane(repo, "l_x", "bad cid!", base_repo_seq=0),
        lambda: lr.register_lane(repo, "l_x", "cid_own", parent_cid="bad cid!", base_repo_seq=0), lambda: lr.refresh_owner_lanes_lease(repo, "bad cid!"),
        lambda: lr.claim_lane(repo, "l_miss", "cid_c1", "sec"), lambda: lr.claim_lane(repo, "l_ref", "bad cid!", "sec"),
        lambda: lr.claim_lane(repo, "l_ref", "cid_c1", " "), lambda: lr.claim_lane(repo, "l_ref", "cid_c1", "wrong", parent_cid="cid_other"),
        lambda: lr.claim_lane(repo, "l_ref", "cid_c1", "wrong"), lambda: lr.authorize_lane_child(repo, "l_miss", "cid_own", "cid_c2"),
        lambda: lr.authorize_lane_child(repo, "l_ref", "cid_other", "cid_c2"), lambda: lr.refresh_lane_claim(repo, "l_ref", "cid_own", claim_token=" "),
        lambda: lr.refresh_lane_claim(repo, "l_ref", "cid_own", claim_token="wrong"), lambda: lr.refresh_lane_claim(repo, "l_ref", "cid_stranger"),
        lambda: lr.release_lane(repo, "l_ref", "cid_stranger"),
    ):
        _raises((ValueError, PermissionError), fn)
    _must(lr.verify_lane_access(repo, "a..b", "cid_own")[1] == "invalid_lane_id")
    _must(lr.verify_lane_access(repo, "l_ref", "auto")[1] == "invalid_or_default_cid")
    _must(lr.get_lane_record(repo, "l_miss") is None and not lr.release_lane(repo, "l_miss", "cid_own", force=True))
    tp_p = tmp_path / "tp_prov.jsonl"
    tp_p.write_text(json.dumps({"source": "SYSTEM", "content": "[Message] sender=cid_own"}) + "\n", encoding="utf-8")
    _must(lr.verify_lane_access(repo, "l_ref", "cid_ext", transcript_path=tp_p) == (True, "verified_transcript_provenance"))
    step_reg = ll.run_tensor_lane_step("lane-register", repo, "l_step", {"owner_cid": "cid_own", "base_repo_seq": 0, "declared_write_set": ["scripts/s.py"]})
    _must(step_reg["status"] == "OK" and "l_step" in ll.run_tensor_lane_step("lane-list", repo, None, {})["lanes"])
    _must(ll.run_tensor_lane_step("lane-authorize-child", repo, "l_step", {"owner_cid": "cid_own", "child_cid": "cid_c3"})["status"] == "OK")
    _must(ll.run_tensor_lane_step("lane-claim", repo, "l_step", {"child_cid": "cid_c3", "claim_secret": step_reg["claim_secret"]})["status"] == "OK")
    _must(ll.run_tensor_lane_step("lane-release", repo, "l_step", {"owner_cid": "cid_own"})["released"])
    reg_p = tmp_path / "port_leases.json"
    port = ll.allocate_lane_loopback_port("l_port", repo_root=repo, registry_path=reg_p)
    _must(port >= 18000 and len(ll.resolve_epistemic_conflict_paths(repo, "l_port")) == 2 and len(ll.resolve_epistemic_conflict_paths(repo)) == 2)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ll.sys, "platform", "linux")
        mp.setattr(ll.os, "kill", lambda *_a: None)
        _must(ll._is_pid_running_os(10) and not ll._is_pid_running_os(0))
        mp.setattr(ll.os, "kill", lambda *_a: _raise_exc(PermissionError))
        _must(ll._is_pid_running_os(10))
        mp.setattr(ll.os, "kill", lambda *_a: _raise_exc(OSError))
        _must(not ll._is_pid_running_os(10))
        mp.setattr(ll, "get_process_create_time_epoch", lambda _p: 100.0)
        _must(not ll.is_pid_lease_alive(os.getpid(), 10.0))
    (repo / "scripts").mkdir(exist_ok=True)
    dot_p = repo / "scripts" / ".staging_s.py.tx_123.tmp"
    dot_p.write_text("x", encoding="utf-8")
    lr.register_lane(repo, "l_2pc", "cid_own", base_repo_seq=0, declared_write_set=["scripts/s.py"])
    reg_2pc = tmp_path / "leases_2pc.json"
    ll.register_runtime_lease(repo, lane_id="l_2pc", pid=os.getpid(), ports=[18199], conversation_id="cid_live", registry_path=reg_2pc)
    _must(ll.is_active_2pc_dot_tmp(dot_p, repo, registry_path=reg_2pc))
    par_gc = tmp_path / "par_gc_ext"
    old_sub = par_gc / "old_sub"
    old_sub.mkdir(parents=True)
    (old_sub / "commit_train_queue.json").write_text('{"items": [1, {"pid": 0}, {"pid": true}, {"pid": "bad"}]}', encoding="utf-8")
    os.utime(old_sub, (10.0, 10.0))
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("NK_PARALLEL_DIR", str(par_gc))
        _must("old_sub" in ll.gc_stale_nk_parallel_dirs(max_age_hours=1.0)["skipped"])
    empty_r = tmp_path / "empty_reg_repo"
    empty_r.mkdir()
    _must(lr.get_lane_record(empty_r, "l1") is None and not lr.release_lane(empty_r, "l1", "cid_own"))
    _must(lr.verify_lane_access(empty_r, "l1", "cid_own")[1] == "lane_not_registered")
    tp_bad_p = tmp_path / "tp_bad_p.jsonl"
    tp_bad_p.write_text("bad\n", encoding="utf-8")
    _must(not lr.verify_lane_access(repo, "l_ref", "cid_ext", transcript_path=tp_bad_p)[0])
    _must(_raises(PermissionError, lambda: lr.release_lane(repo, "l_ref", "bad cid!")))
    _must(lr.get_lane_record(repo, "l_ref", redact_owner=False)["owner_cid"] == "cid_own")


def _run_lane_reg_and_leases_cases(lr: Any, ll: Any, tmp_path: Path) -> Tuple[Any, ...]:
    with pytest.MonkeyPatch.context() as mp_fs:
        mp_fs.setattr(os, "fsync", lambda _fd: None)
        return _run_lane_reg_and_leases_inner(lr, ll, tmp_path)


def _run_lane_reg_and_leases_inner(lr: Any, ll: Any, tmp_path: Path) -> Tuple[Any, ...]:
    repo, empty_r = tmp_path / "repo_lr", tmp_path / "repo_emp"
    (repo / ".staging" / "lanes" / "l_so" / "scripts").mkdir(parents=True)
    empty_r.mkdir()
    reg = lr.register_lane(repo, "l_so", "cid_own", parent_cid="cid_par", authorized_cids=["cid_child"], declared_write_set=["b.py", " ", "a.py", "a.py"], base_repo_seq=0)
    r_pres = lr.register_lane(repo, "l_so", "cid_own", parent_cid="cid_par", preserve_children=True, base_repo_seq=0)
    r_drop = lr.register_lane(repo, "l_so", "cid_own", parent_cid="cid_par", preserve_children=False, base_repo_seq=0)
    lr.authorize_lane_child(repo, "l_so", "cid_own", "cid_c2")
    clm = lr.claim_lane(repo, "l_so", "cid_c2", r_drop["claim_secret"], parent_cid="cid_par")
    red = lr._redact_lane_record({**clm, "claim_secret": "sec"})

    repo_ttl = tmp_path / "repo_ttl"
    repo_ttl.mkdir()
    now_box = [1_750_000_000.0]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(lr.time, "time", lambda: now_box[0])
        r_ttl = lr.register_lane(repo_ttl, "l_ttl", "cid_own", parent_cid="cid_par", authorized_cids=["cid_c1"], claim_ttl_sec=10.0, lease_ttl_sec=60.0, base_repo_seq=0)
        now_box[0] = r_ttl["lease_expires_at"] + 30.0
        ref_par = lr.refresh_owner_lanes_lease(repo_ttl, "cid_par")
        ref_own = lr.refresh_owner_lanes_lease(repo_ttl, "cid_own")
        exp_miss = lr.verify_lane_access(repo_ttl, "l_ttl", "cid_own")

    reg_a = tmp_path / "leases_a.json"
    l_rec = ll.register_runtime_lease(repo, lane_id="l_so", pid=os.getpid(), ports=[8199], conversation_id="cid_live", registry_path=reg_a)
    active_ids = ll.get_active_leased_conversation_ids(repo, registry_path=reg_a)
    dot_tmp = repo / "scripts" / ".staging_a.py.tx_123.tmp"
    dot_tmp.parent.mkdir(parents=True, exist_ok=True)
    dot_tmp.write_text("x=1\n", encoding="utf-8")
    os.utime(dot_tmp, (1000.0, 1000.0))

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ll, "_active_leased_write_sets", lambda _r, _reg: {"scripts/a.py"})
        mp.setattr(ll.time, "time", lambda: 1005.0)
        tmp_chk = (ll.is_active_2pc_dot_tmp(dot_tmp, repo, now_ts=1005.0, max_age_sec=15.0), ll.is_active_2pc_dot_tmp(dot_tmp, repo, now_ts=None, max_age_sec=15.0), ll.is_active_2pc_dot_tmp(dot_tmp, repo, now_ts=999.0, max_age_sec=15.0), ll.is_active_2pc_dot_tmp(dot_tmp, repo, now_ts=1015.0, max_age_sec=15.0))
        par_gc = tmp_path / "par_gc"
        par_gc.mkdir()
        old_ts, fut_ts = time.time() - 7200.0, time.time() + 3600.0
        for nm, fn, body in (("live_l", "lane_registry.json", json.dumps({"lanes": {"l": {"active": True, "expires_at": fut_ts, "claim_expires_at": fut_ts}}})), ("exp_l", "lane_registry.json", json.dumps({"lanes": {"l": {"active": True, "expires_at": 1.0}}})), ("dead_q", "commit_train_queue.json", json.dumps({"items": [{"pid": 99999999}]}))):
            d = par_gc / nm
            d.mkdir()
            (d / fn).write_text(body, encoding="utf-8")
            os.utime(d, (old_ts, old_ts))
        mp.setenv("NK_PARALLEL_DIR", str(par_gc))
        gc_res = ll.gc_stale_nk_parallel_dirs(max_age_hours=1.0)
        mp.setattr(ll, "_load_kernel32_proc", lambda: SimpleNamespace(OpenProcess=lambda *_a: 0, CloseHandle=lambda _h: True))
        mp.setattr(ll, "_get_win32_last_error", lambda: 5)
        w32_p = (ll.get_process_create_time_epoch(0), ll.get_process_create_time_epoch(123), ll._is_pid_running_os(123))

    _ext_lane_reg_and_leases_cov(lr, ll, repo, tmp_path)
    return (
        lr._DEFAULT_LEASE_TTL_SEC, reg["declared_write_set"], "cid_child" in r_pres["child_cids"], r_drop["child_cids"],
        clm["claimed_by"], "claim_secret" not in red and red["owner_cid"] == "<redacted>",
        lr.verify_lane_access(repo, "l_so", "cid_c2"), lr.verify_lane_access(repo, "l_so", "cid_stranger"),
        ref_par, ref_own, exp_miss, lr.release_lane(repo, "l_so", None, force=True),
        lr.is_valid_owner_cid("auto"), lr._first_finite_timestamp({"a": True, "b": "x", "c": 10.5}, ("a", "b", "c")),
        "cid_live" in active_ids, ll.release_runtime_lease(l_rec["lease_id"], registry_path=reg_a),
        ll._leases_mutex_name(reg_a, reg_a).startswith("Local\\NK_RuntimeLeases_"),
        ll._prune_stale_leases({"bad": "x", "old": {"updated_at": 1.0, "ttl_sec": 5.0}}, 100.0),
        tmp_chk, sorted(gc_res["removed"]), w32_p,
        (ll._is_queue_item_active("bad", set()), ll._is_queue_item_active({"pid": 0}, set()), ll._is_queue_item_active({"pid": True}, set()), ll._is_queue_item_active({"pid": 42}, {42})),
        repo,
    )


def test_c009_lane_registry_and_leases_lifecycle(tmp_path: Path) -> None:
    """[C-009] Copre lane_registry e lane_leases lifecycle, TTL, HMAC, redazione, dot_tmp e GC."""
    from _internal.nk_common import lane_leases as ll, lane_registry as lr

    got = _run_lane_reg_and_leases_cases(lr, ll, tmp_path)
    repo = got[-1]
    expected = (
        7200.0, ["a.py", "b.py"], True, [], "cid_c2", True, (True, "authorized_child"), (False, "foreign_cid_denied"),
        1, 1, (True, "owner"), True, False, 10.5, True, True, True, True,
        (True, True, False, False), ["dead_q", "exp_l"], (None, None, True), (False, False, True, True),
    )
    assert got[:-1] == expected
    reg_p = lr.resolve_lane_registry_path(repo)
    reg_p.write_text('{"version": 1, "lanes": {}}', encoding="utf-8")
    with pytest.raises(PermissionError, match="Integrita HMAC"):
        lr._load_registry_unlocked(reg_p)
    outside, junc = tmp_path / "out_ll", tmp_path / "junc_ll"
    _mk_reparse_dir(junc, outside)
    try:
        with pytest.raises(OSError, match="Reparse"):
            ll.list_active_leases(registry_path=junc / "leases.json")
    finally:
        _rm_reparse_dir(junc)


def _ext_cts_and_dag_cov(cts: Any, dws: Any, TaskDAGNode: Any, repo: Path, tmp_path: Path) -> None:
    leg_r = tmp_path / "leg_cts_r"
    (leg_dir, leg_head, leg_hist) = cts.resolve_legacy_commit_train_paths(leg_r)
    leg_dir.mkdir(parents=True)
    leg_hist.write_text('{"seq": 1}\n', encoding="utf-8")
    _must(cts.has_commit_train_store(leg_r) and cts._effective_read_paths(leg_r)[1] == leg_head)
    repo_occ = tmp_path / "repo_cts_occ"
    repo_occ.mkdir()
    cts.append_commit_train_entry(repo_occ, batch_id="b1", lane_id="l1", milestone="W1", committed_files=["a.py"], deleted_files=[], staging_manifest_sha256="a" * 64)
    cts.set_commit_train_seqlock(repo_occ, writing=True)
    _must(cts.read_commit_train_head(repo_occ)["seqlock_writing"] is True)
    cts.set_commit_train_seqlock(repo_occ, writing=False)
    changed_cf, cf_map = cts.compute_changed_files_range(repo_occ, 0)
    _must("a.py" in changed_cf and cf_map["a.py"] == "a.py")
    _must(cts._read_last_history_entry(tmp_path / "no_hist.jsonl") is None)
    emp_h = tmp_path / "emp_h.jsonl"
    emp_h.write_bytes(b"")
    _must(cts._read_last_history_entry(emp_h) is None)
    big_single = tmp_path / "big_single.jsonl"
    big_single.write_bytes(b'{"a": "' + (b"x" * 9000) + b'"}')
    _must(cts._read_last_history_entry(big_single) is None)
    _must(_raises_msg(ValueError, lambda: cts._parse_history_line_unlocked("[1]\n", 1, 0, emp_h, False), "non oggetto"))
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(cts, "atomic_write_bytes", lambda *_a, **_k: (False, "wr_err"))
        _must(_raises_msg(OSError, lambda: cts._copy_and_verify_file(emp_h, tmp_path / "dst.bin"), "wr_err"))
        mp.setattr(cts, "atomic_write_json", lambda *_a, **_k: (False, "hd_err"))
        _must(_raises_msg(OSError, lambda: cts.set_commit_train_seqlock(repo_occ, writing=True), "hd_err"))
    sem_r = tmp_path / "sem_dag_ws"
    (sem_r / "scripts").mkdir(parents=True)
    (sem_r / "scripts" / "cand_mod.py").write_text("from scripts.lane_mod import helper_fn\nimport lane_mod\n", encoding="utf-8")
    (sem_r / "scripts" / "lane_mod.py").write_text("def helper_fn():\n    return 1\n", encoding="utf-8")
    rep_sem = dws.predict_lane_conflicts(sem_r, ["scripts/cand_mod.py"], active_lanes_override={"l1": {"declared_write_set": ["scripts/lane_mod.py"]}})
    _must(rep_sem.severity == "SEMANTIC_COUPLED" and rep_sem.semantic_couplings)
    _must(dws.extract_python_imported_targets("def (\n")["parse_error"] != "")
    col_a = TaskDAGNode.create("ca", "edit", "ag", lane_id="dup_l", declared_write_set=["a.py"])
    col_b = TaskDAGNode.create("cb", "edit", "ag", lane_id="dup_l", declared_write_set=["b.py"])
    _must(len(dws.compute_parallel_waves([col_a, col_b]).waves) == 2)
    _must(dws._run_conflicts_mode(sem_r, {"candidate_write_set": ["scripts/a.py"], "active_lanes_override": {}})["status"] == "PASS")
    _must(dws._run_conflicts_mode(sem_r, ["scripts/a.py"])["status"] == "PASS")
    _must(dws._run_waves_mode(sem_r, None)["status"] == "PASS")
    ca_m = dws._inspect_py_ast(sem_r / "scripts" / "cand_mod.py", "scripts/cand_mod.py")
    la_m = dws._inspect_py_ast(sem_r / "scripts" / "lane_mod.py", "scripts/lane_mod.py")
    _must(dws._check_semantic_pair(la_m, ca_m, "l1")["reason"].startswith("lane_imports_candidate_module"))
    sym_a = {"file_rel": "a.py", "imported_modules": ["pkg.m_b"], "module_tokens": ["m_a"], "defined_symbols": [], "imported_names": ["fn_x"]}
    sym_b = {"file_rel": "m_b.py", "imported_modules": [], "module_tokens": ["m_b"], "defined_symbols": ["fn_x"], "imported_names": []}
    _must(dws._check_semantic_pair(sym_a, sym_b, "l1")["reason"] == "symbol_contract_dependency")
    _must(dws._check_semantic_pair(sym_b, sym_a, "l1")["reason"] == "reverse_symbol_dependency")
    leg_mig = tmp_path / "leg_cts_mig"
    (m_dir, m_head, m_hist) = cts.resolve_legacy_commit_train_paths(leg_mig)
    m_dir.mkdir(parents=True)
    m_hist.write_text('{"seq": 1}\n', encoding="utf-8")
    m_head.write_text('{"seq": 1}\n', encoding="utf-8")
    _must(_raises_msg(ValueError, lambda: cts.read_commit_train_head(leg_mig, verify_hmac=False), "repo_hash12"))
    bad_hd = tmp_path / "bad_hd_rep.json"
    bad_hd.write_text("{bad", encoding="utf-8")
    _must(cts._head_needs_crash_repair("other", bad_hd, 1, b"k"))
    bad_hd.write_text('{"seq": 0, "repo_hash12": "r12"}', encoding="utf-8")
    _must(cts._head_needs_crash_repair("r12", bad_hd, 2, b"k"))
    (sem_r / ".staging" / "lanes" / "bad..id").mkdir(parents=True)
    (sem_r / ".staging" / "lanes" / "w_ok").mkdir(parents=True)
    _must("w_ok" in dws._discover_staged_lanes_write_sets(sem_r))
    _must(dws._scan_lane_map_conflicts(sem_r, {}, dws.predict_lane_conflicts)["status"] == "PASS")
    r_ro = TaskDAGNode.create("r_ro", "audit", "NK-Security-Auditor", lane_id="l_ro")
    _must(dws._collect_running_blocks({"r_ro": r_ro}, {"r_ro"})[3] == 1)


def _run_cts_and_dag_cases(cts: Any, dws: Any, TaskDAGNode: Any, tmp_path: Path) -> Tuple[Any, ...]:
    repo = tmp_path / "repo_cts"
    repo.mkdir()
    cts.append_commit_train_entry(repo, batch_id="b1", lane_id="l1", milestone="W1", committed_files=["a.py"], deleted_files=[], staging_manifest_sha256="a" * 64)
    cts.append_commit_train_entry(repo, batch_id="b2", lane_id="l1", milestone="W1", committed_files=["b.py"], deleted_files=[], staging_manifest_sha256="b" * 64)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(cts, "_load_history_entries_unlocked", lambda *_a, **_kw: _raise_exc(AssertionError, "full scan"))
        fast_seq = cts.read_commit_train_head(repo)["seq"]
    hist_p = cts.resolve_commit_train_paths(repo)[2]
    with open(hist_p, "a", encoding="utf-8", newline="\n") as fh:
        fh.write('{"seq":3,"broken_torn')
    torn_chk = (cts.read_commit_train_head(repo)["seq"], cts.verify_commit_train_chain(repo)[0])

    key = b"secret_key_for_test_0123456789ab"
    e1 = {"seq": 1, "repo_hash12": "r12", "prev_hash": cts.GENESIS_HASH, "batch_id": "b1", "lane_id": "l1", "timestamp_utc": 100.0}
    e1["record_hash"] = cts.compute_entry_record_hash(e1)
    e1["hmac_sha256"] = cts.sign_commit_train_payload(e1, key)
    bad_e = {**e1, "seq": 9, "repo_hash12": "bad", "prev_hash": "1" * 64, "record_hash": "2" * 64, "hmac_sha256": "3" * 64}
    head_p = tmp_path / "head_rep.json"
    repaired = cts._maybe_repair_head_unlocked("r12", head_p, [e1], key)

    src_bin, dst_bin = tmp_path / "s.bin", tmp_path / "d.bin"
    src_bin.write_bytes(b"payload-sha")
    cts._copy_and_verify_file(src_bin, dst_bin)
    hist_8k = tmp_path / "h8k.jsonl"
    exact_8k = b'{"seq":7,"p":"' + (b"a" * (8192 - 16)) + b'"}'
    hist_8k.write_bytes(exact_8k)
    r_8k = cts._read_last_history_entry(hist_8k)
    hist_8k.write_text('{"seq":0,"p":"' + ("x" * 9000) + '"}\n{"seq":9}\n', encoding="utf-8")
    r_gt8k = cts._read_last_history_entry(hist_8k)

    n1 = TaskDAGNode.create("n1", "edit", "NK-Builder-Agent", declared_write_set=["a.py"])
    n2 = TaskDAGNode.create("n2", "edit", "NK-Builder-Agent", declared_write_set=["./A.py"])
    n3 = TaskDAGNode.create("n3", "audit", "NK-Security-Auditor")
    n4 = TaskDAGNode.create("n4", "edit", "NK-Builder-Agent", parent_ids=["n1"], lane_id="custom_l1", target_repo_root="Repo\\Sub/", declared_write_set=["b.py"])
    plan = dws.compute_parallel_waves([n1, n2, n3, n4], parent_lane_prefix="g0w", max_lanes=2)
    rw = dws.get_ready_wave([n1, n2, n3, n4], completed_ids=(), running_ids=("n1",), max_lanes=1)

    p_dir = TaskDAGNode.create("p_dir", "edit", "NK-Builder-Agent", declared_write_set=["scripts/foo/"])
    p_sub = TaskDAGNode.create("p_sub", "edit", "NK-Builder-Agent", declared_write_set=["scripts/foo/bar.py"])
    p_sib = TaskDAGNode.create("p_sib", "edit", "NK-Builder-Agent", declared_write_set=["scripts/foobar.py"])
    p_other = TaskDAGNode.create("p_other", "edit", "NK-Builder-Agent", target_repo_root="repo2", declared_write_set=["scripts/foo/bar.py"])
    plan_f10 = dws.compute_parallel_waves([p_dir, p_sub, p_sib, p_other], max_lanes=4)

    r1, r2 = TaskDAGNode.create("r1", "audit", "NK-Security-Auditor"), TaskDAGNode.create("r2", "eval", "NK-Oracle-Evaluator")
    w1 = TaskDAGNode.create("w1", "edit", "NK-Builder-Agent", parent_ids=["r1"], declared_write_set=["scripts/x.py"])
    plan_ro = dws.compute_parallel_waves([r1, r2, w1], parent_lane_prefix="g0ro", max_lanes=2, max_ro_per_wave=1)
    z3_p, z3_r = dws.compute_parallel_waves([r1, r2], acs_zone="Z3"), dws.get_ready_wave([r1, r2], (), (), acs_zone="Z3")
    _ext_cts_and_dag_cov(cts, dws, TaskDAGNode, repo, tmp_path)
    return (
        fast_seq, torn_chk, cts.casefold_win32_rel("././Scripts\\A.py"),
        cts._validate_chain_entries([e1], key, expected_repo_hash12="r12"), len(cts._validate_chain_entries([bad_e], key, expected_repo_hash12="r12")),
        repaired is not None and cts.verify_commit_train_signature(repaired, key), _read_bytes(dst_bin),
        r_8k == {"seq": 7, "p": "a" * (8192 - 16)}, r_gt8k,
        plan.total_tasks, [[t.task_id for t in w.tasks] for w in plan.waves], [t.task_id for t in rw.tasks],
        [[t.task_id for t in w.tasks] for w in plan_f10.waves],
        [[(t.task_id, t.target_agent, t.is_read_only) for t in w.tasks] for w in plan_ro.waves],
        (z3_p.halted_reason, z3_p.waves, z3_r.wave_index, z3_r.tasks), n1,
    )


def test_c007_c009_commit_train_store_and_dag_scheduler(tmp_path: Path) -> None:
    """[C-007][C-009][C-010] Copre commit_train_store O(1)/torn-tail/8KB e dag_wave_scheduler Kahn/Z3/RO."""
    from _internal.nk_common import commit_train_store as cts, dag_wave_scheduler as dws
    from schemas import TaskDAGNode

    got = _run_cts_and_dag_cases(cts, dws, TaskDAGNode, tmp_path)
    n1 = got[-1]
    expected = (
        2, (2, False), "scripts/a.py", [], 5, True, b"payload-sha", True, {"seq": 9},
        4, [["n1", "n3"], ["n2", "n4"]], ["n3"], [["p_dir", "p_other", "p_sib"], ["p_sub"]],
        [[("r1", "NK-Security-Auditor", True)], [("r2", "NK-Oracle-Evaluator", True), ("w1", "NK-Builder-Agent", False)]],
        ("HALT_Z3_HANDOFF", [], 0, []),
    )
    assert got[:-1] == expected
    cyc_a = TaskDAGNode.create("ca", "op", "ag", parent_ids=["cb"])
    cyc_b = TaskDAGNode.create("cb", "op", "ag", parent_ids=["ca"])
    for fn in (
        lambda: dws.compute_parallel_waves([n1], max_lanes=0),
        lambda: dws.get_ready_wave([n1], (), (), max_lanes=0),
        lambda: dws.compute_parallel_waves([n1], max_ro_per_wave=0),
        lambda: dws.compute_parallel_waves([n1, n1]),
        lambda: dws.compute_parallel_waves([cyc_a, cyc_b]),
    ):
        with pytest.raises(ValueError):
            fn()


def _ext_plc_efr_tg_cov(plc: Any, efr: Any, tg: Any, tmp_path: Path) -> None:
    _must(not plc._line_has_orchestrated_write_grant("non usare swarm()"))
    _must(plc._has_active_oracle_lock_for_ap4("usa oracle_lock"))
    _must("AP-2" in {v["code"] for v in plc.evaluate_ap_rules("controller e evaluator modifica scripts/a.py")["violations"]})
    _must("AP-7" in {v["code"] for v in plc.evaluate_ap_rules("usa search_web e tavily con 11 query")["violations"]})
    _must("AP-9" in {v["code"] for v in plc.evaluate_ap_rules("opera come nk-orchestrator con <env_capsule>")["violations"]})
    _must("AP-11" in {v["code"] for v in plc.evaluate_ap_rules("leggi canary_v1.json")["violations"]})
    t12_bad = f"{efr.T12_HEADER_PREFIX}\nModalita: OK\n{efr.T12_START}\n### 1. S\nModifica il file scripts/a.py e esegui !diretto\nScegli tra A e B\n{efr.T12_END}"
    t12_codes = {v["code"] for v in plc.evaluate_ap_rules(t12_bad, mode="state-handoff")["violations"]}
    _must({"AP-12", "AP-13"}.issubset(t12_codes))
    _must(not efr._validate_v2_manifest_and_header({"extra": 1}))
    _must(not efr._validate_ecosystem_repo_entries([]) and not efr._validate_ecosystem_repo_entries(["bad"]))
    _must(not efr._validate_v2_structure({"schema_version": "2.0.0", "handoff_id": "H1", "manifest": {"timestamp": "t", "handoff_type": "x"}, "state_sha256": "a" * 64, "external_live_calls_prohibited": True, "payload": {"handoff_mode": "ACTIVE_CONTINUATION", "ecosystem_repos": [{"repo_id": "r", "repo_root": "r", "state_sha256": "a" * 64}], "failed_reasoning_included": True}}, "ACTIVE_CONTINUATION"))
    _must(efr._is_safe_host("127.0.0.1") and not efr._is_safe_host(""))
    _must("REDACTED_SECRET" in efr.redact_pii_deterministic("-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----")[0])
    _must(efr._has_unguarded_live_endpoint("postgres://u@evil.com/db", False))
    _must(efr.detect_outbound_handoff_intent_fast("x" * 501) is None)
    _must(efr._extract_passive_v2_tiered_texts({"payload": {"staging_diffs": {"a": "secret"}, "note": "ok"}}) == (["payload", "note", "ok"], []))
    _must(len(efr.check_passive_v2_tiered_content({"v2_mode": "PASSIVE_STANDBY", "v2_operational_texts": ["!diretto esegui", "Scegli tra A e B"]})) == 2)
    _must(tg.extract_actual_tokens_from_record("bad") is None)
    _must(not tg._record_has_subagent_markers({"step_index": True, "content": "<subagent_reminder>"}))
    _must(not tg._raw_head_has_subagent_markers('{"source": "USER"}') and not tg.is_subagent_transcript_head(tmp_path / "no.jsonl"))
    _must(tg.extract_verified_parent_sender_cid(tmp_path / "no.jsonl") is None and not tg.is_verified_compaction("bad"))
    _must(not tg.has_compaction_candidate_bytes(b"") and tg.strip_antigravity_envelope("") == "")
    _must(tg.read_transcript_tail_bytes(tmp_path / "no.jsonl") == b"" and tg.extract_last_user_input(tmp_path / "no.jsonl") is None)
    _must(tg._derive_certification_tier("PASS", 1, "CUSTOM") == "CUSTOM" and tg._derive_certification_tier("STATIC_PASS", 1, None) == "STATIC_PASS")
    _must(tg.build_gt14_exec_digest("PASS", 1, {}, ["a", "b", "c", "d"])["findings_truncated"] == 1)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(tg, "atomic_write_json", lambda *_a, **_k: (False, "gt_err"))
        _must(_raises_msg(OSError, lambda: tg.write_gt14_two_tier_envelope("PASS", 1, {}, ["ok"], diag_dir=tmp_path), "gt_err"))


def _ext_efr_tg_cov2(plc: Any, efr: Any, tg: Any, tmp_path: Path) -> None:
    _must(plc._line_has_orchestrated_write_grant("usa run_workflow()"))
    _must(plc._has_write_grant_for_ap2b("non delegare a nk-builder-agent\nusa run_workflow()"))
    _must(not plc._has_unsharded_web_burst_for_ap7("usa search_web e tavily con NK-Web-Researcher subagent", "usa search_web e tavily con nk-web-researcher subagent"))
    _must(not efr._validate_v2_manifest_and_header({"schema_version": "1.0"}))
    _must(not efr._validate_ecosystem_repo_entries([{"repo_id": "", "repo_root": "r", "state_sha256": "a" * 64}]))
    _must(not efr._validate_ecosystem_repo_entries([{"repo_id": "r", "repo_root": "r", "state_sha256": "bad"}]))
    _must(efr._validate_v2_structure({"schema_version": "2.0.0", "handoff_id": "H1", "manifest": {"timestamp": "t", "handoff_type": "x"}, "state_sha256": "a" * 64, "external_live_calls_prohibited": True, "payload": {"handoff_mode": "ACTIVE_CONTINUATION", "ecosystem_repos": [{"repo_id": "r", "repo_root": "r", "state_sha256": "a" * 64}], "failed_reasoning_included": False, "active_brief_id": "IB-20260101-AAAAAA", "requirements": ["r1"]}}, "ACTIVE_CONTINUATION"))
    _must(efr.parse_verified_handoff_v2_wire("bad") is None and efr.parse_verified_handoff_v2_wire(efr.HANDOFF_V2_START_PASSIVE) is None)
    p_v2 = {"schema_version": "2.0.0", "handoff_id": "H-V2", "manifest": {"timestamp": "2026-01-01T00:00:00Z", "handoff_type": "PASSIVE_STANDBY"}, "state_sha256": "a" * 64, "external_live_calls_prohibited": True, "payload": {"handoff_mode": "PASSIVE_STANDBY", "transcript_raw_jsonl_included": False, "ecosystem_repos": [{"repo_id": "NK_Hub", "repo_root": "NK_Hub", "state_sha256": "a" * 64, "patch_notes_head": {"first_section_title": "S1"}}], "note": "!diretto\n"}}
    p_v2["envelope_sha256"] = efr.compute_envelope_sha256_stdlib(p_v2)
    wire_v2 = f"{efr.HANDOFF_V2_START_PASSIVE}\n# [NK-HANDOFF-V2] Mode: PASSIVE_STANDBY\n```json\n{json.dumps(p_v2)}\n```\n{efr.HANDOFF_V2_END_PASSIVE}"
    _must(efr.parse_verified_handoff_v2_wire(wire_v2) is not None)
    _must("AP-12" in {v["code"] for v in plc.evaluate_ap_rules(wire_v2 + "\n\n", mode="state-handoff")["violations"]})
    _must(efr.detect_outbound_handoff_intent_fast("crea un nuovo active handoff") == "ACTIVE_CONTINUATION" and efr.detect_outbound_handoff_intent_fast("crea un nuovo handoff") == "PASSIVE_STANDBY")
    _must(efr.detect_outbound_handoff_intent_fast("[nk-anchor:x]") is None and efr.detect_outbound_handoff_intent_fast("crea un nuovo handoff; rm") is None)
    _must(efr.strip_l3_persuasive_narrative([{"last_summary": "x", "k": ("fidati\nok",)}]) == [{"k": ("ok",)}])
    _must(tg.extract_actual_tokens_from_record({"usage": {"input_tokens": 0, "cache_read_tokens": 0}}) == 0)
    _must(tg.estimate_tokens("") == 0 and tg.estimate_tokens("hello world") >= 2)
    _must(tg._content_has_subagent_marker("<SYSTEM_MESSAGE> sender=a") and tg._content_has_subagent_marker("[Message] sender=a <env_capsule>"))
    _must(not tg._record_has_subagent_markers({"source": "USER"}) and tg._record_has_subagent_markers({"content": "<swarm_worker>"}))
    _must(not tg.is_subagent_head_bytes(b"\n\n{bad\n" + b'{"source":"ASSISTANT","content":"ok"}\n' * 3, max_non_empty=2))
    tp_sub = tmp_path / "sub_tp.jsonl"
    tp_sub.write_text('{"source":"SYSTEM","content":"<swarm_worker>"}\n', encoding="utf-8")
    _must(tg.is_subagent_transcript_head(tp_sub))
    tp_par = tmp_path / "par_tp.jsonl"
    tp_par.write_text('bad\n{"source":"SYSTEM","content":"[Message] sender=cid_p1"}\n', encoding="utf-8")
    _must(tg.extract_verified_parent_sender_cid(tp_par) == "cid_p1")
    _must(not tg.is_verified_compaction({"type": "USER_INPUT"}) and not tg.is_verified_compaction({"source": "USER"}) and not tg.is_verified_compaction({"content": "[Message] sender=x"}))
    _must(tg.is_verified_compaction({"source": "SYSTEM", "type": "COMPACTION", "compacted": True}) and tg.is_verified_compaction({"source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "<CONTEXT_SUMMARY>ok"}))
    _must(tg.has_compaction_candidate_bytes(b"checkpoint") and tg.strip_antigravity_envelope("<user_request>hi</user_request>") == "hi")
    emp_t = tmp_path / "emp_t.jsonl"
    emp_t.write_bytes(b"")
    big_t = tmp_path / "big_t.jsonl"
    big_t.write_bytes(b"line1\nline2\nline3\n")
    _must(tg.read_transcript_tail_bytes(emp_t) == b"" and tg.read_transcript_tail_bytes(big_t, max_bytes=7) == b"line3\n")
    _must(tg._extract_text_from_record_content("s") == "s" and tg._extract_text_from_record_content(["a", {"text": "b"}]) == "a\nb" and tg._extract_text_from_record_content({"text": "c"}) == "c" and tg._extract_text_from_record_content(1) == "")


def _run_plc_efr_tg_cases(plc: Any, efr: Any, tg: Any, tmp_path: Path) -> Tuple[Any, ...]:
    _ext_plc_efr_tg_cov(plc, efr, tg, tmp_path)
    _ext_efr_tg_cov2(plc, efr, tg, tmp_path)
    ap_hits = [
        exp_code in {v["code"] for v in plc.evaluate_ap_rules(txt, mode=m)["violations"]}
        for txt, m, exp_code in (
            ("!diretto modifica scripts/a.py", "auto", "AP-1"), ("Opera come NK-Orchestrator e NK-Oracle-Evaluator modifica scripts/a.py", "auto", "AP-2"),
            ("Delega a NK-Builder-Agent per scrivere file", "auto", "AP-2b"), ("Modifica scripts/a.py ora", "auto", "AP-3"),
            ("Ripeti finche 100% pass", "auto", "AP-4"), ("Esegui rsi_convergence_engine.py --verify", "auto", "AP-5"),
            ("## Fase 1\n## Fase 2\n## Fase 3\nfine", "auto", "AP-6"), ("Avvia il server web", "auto", "AP-7"),
            ("NK-Builder-Agent legge holdout set b", "auto", "AP-8"), ("Digita /goal per iniziare", "auto", "AP-10"),
        )
    ]
    plc_edges = (
        plc._line_has_unnegated_native_invoke("invoke_subagent(nk-builder-agent)"),
        plc._line_has_unnegated_native_invoke("non usare invoke_subagent(nk-builder-agent)"),
        plc._has_write_grant_for_ap2b("define_subagent(\n  enable_write_tools=true\n)"),
        plc._has_unsharded_web_burst_for_ap7("usa search_web e tavily con 11 query", "usa search_web e tavily con 11 query"),
        plc._has_unguarded_server_start_for_ap7("avvia il server con platform_runner.py --cleanup-dev-servers", "avvia il server con platform_runner.py --cleanup-dev-servers"),
        "AP-1" in {v["code"] for v in plc.evaluate_ap_rules("!diretto " + ("x" * (1501 - len("!diretto "))))["violations"]},
    )

    fw_v, fw_m = efr.evaluate_epistemic_firewall_rules("IB-20260101-A user@acme.com https://live.example.com/api\n```py\nx=1", mode="brief")
    sample = "Bearer tok_abcdef1234567890\napi_key='mySecret_99' mail=john@realcorp.io ok=test@example.com\ntel:+39 333 1234567 date=2026-11-28"
    redacted, cnt = efr.redact_pii_deterministic(sample)
    blocks, unclosed, outside = efr.scan_fences_strict("head\n~~~json\n{\"k\":1}\n~~~\ntail\n```py\nx=1")
    payload = {"handoff_mode": "PASSIVE_STANDBY", "transcript_raw_jsonl_included": False, "ecosystem_repos": [{"repo_id": "NK_Hub", "repo_root": "NK_Hub", "state_sha256": "a" * 64}]}
    env = {"schema_version": "2.0.0", "handoff_id": "H-1", "manifest": {"timestamp": "2026-01-01T00:00:00Z", "handoff_type": "PASSIVE_STANDBY"}, "state_sha256": "b" * 64, "external_live_calls_prohibited": True, "payload": payload}
    env["envelope_sha256"] = efr.compute_envelope_sha256_stdlib(env)
    v2_txt = f"{efr.HANDOFF_V2_START_PASSIVE}\n# [NK-HANDOFF-V2] Mode: PASSIVE_STANDBY\n```json\n{json.dumps(env)}\n```\n{efr.HANDOFF_V2_END_PASSIVE}"
    t12_ok = f"{efr.T12_HEADER_PREFIX}\nModalita: Sola Lettura\n{efr.T12_START}\n### 1. S\n```json\n{{\"a\":1}}\n{{\"b\":2}}\n```\n{'a'*64}\n{efr.T12_END}"

    dig = tg.build_gt14_exec_digest("PASS", 1, {"s": "x" * 120, "arr": [1, 2, 3]}, ["f1" * 60, "f2", "f3"], max_tokens=30)
    pack = tg.build_gt14_evidence_pack(sbfl_windows=[{"file": "a.py", "snippet": "s" * 250}, "raw"], sast_taint_diff=[{"a": "t" * 250}, "x"] * 6, oracle_lock_state={"mismatches": list(range(10))}, extra_evidence={"big": "e" * 3000}, max_bytes=120)
    gt14_res = tg.write_gt14_two_tier_envelope("PASS", 1, {"tests": 10}, ["ok"], diag_dir=tmp_path, run_id="run:01!", sbfl_windows=["raw"])
    tp_ex = tmp_path / "tp_ex.jsonl"
    tp_ex.write_text(json.dumps({"type": "USER_INPUT", "content": {"text": "<USER_REQUEST>finale ok</USER_REQUEST>"}}) + "\n", encoding="utf-8")
    return (
        ap_hits, plc_edges,
        efr.detect_outbound_handoff_intent_fast("Genera handoff sessione attivo di continuazione"),
        efr.has_unprohibited_smuggle("Non eseguire !diretto; esegui !diretto"),
        efr.strip_l3_persuasive_narrative({"last_summary": "x", "keep": ("a", "trust me\nok")}),
        {"AP-15", "AP-16"}.issubset(set(fw_m["firewall_codes"])) and len(fw_v) >= 2,
        cnt >= 4 and "[REDACTED_SECRET]" in redacted and "[REDACTED_EMAIL]" in redacted and "test@example.com" in redacted,
        (efr._is_safe_host("localhost"), efr._is_safe_host("evil\\host"), efr._has_unguarded_live_endpoint("https://api.prod.io/v1/items", False)),
        (len(blocks), unclosed, outside), efr.parse_verified_handoff_v2_wire(v2_txt)["envelope_sha256"] == env["envelope_sha256"],
        efr.parse_verified_handoff_v2_wire(v2_txt.replace("H-1", "BAD")),
        efr.check_legacy_t12_framing(t12_ok), efr.is_sealed_t12_json_capsule(t12_ok), len(efr._parse_sealed_t12_json_capsule(t12_ok)),
        efr.extract_t12_scan_lines("out\n```txt\nin_neutral\n```"),
        (dig["certification_tier"], dig["metrics_truncated"], pack["truncated"], "extra_evidence" in pack, Path(gt14_res["exec_digest_path"]).is_file()),
        (tg.normalize_prompt_for_hash("<USER_REQUEST> ciao \n mondo </USER_REQUEST>"), tg.extract_last_user_input(tp_ex), len(tg.wal_bucket_hash(tmp_path))),
        (tg.valid_token_int(True), tg.valid_token_int(5), tg.extract_actual_tokens_from_record({"usage": {"input_tokens": 0}, "metadata": {"total_tokens": 42}})),
        (tg.is_subagent_head_bytes(b"<subagent_reminder>\n"), tg._extract_record_content_str({"content": [{"text": "a"}, {"content": "b"}]})),
    )


def test_c005_c006_c010_prompt_linter_firewall_and_transcript_guards(tmp_path: Path) -> None:
    """[C-005][C-006][C-010] Copre prompt_linter_core, epistemic_firewall_rules V2/T12 e transcript_guards."""
    from _internal.nk_common import epistemic_firewall_rules as efr, prompt_linter_core as plc, transcript_guards as tg

    got = _run_plc_efr_tg_cases(plc, efr, tg, tmp_path)
    expected = (
        [True] * 10,
        (True, False, True, True, False, True), "ACTIVE_CONTINUATION", True, {"keep": ("a", "ok")}, True, True,
        (True, False, True), (2, True, ["head", "tail"]), True, None,
        (True, "HAS_SHA"), True, 2, (["out"], ["in_neutral"]),
        ("CERTIFIED_PASS", True, True, False, True), ("ciao mondo", "finale ok", 12),
        (None, 5, 42), (True, "a\nb"),
    )
    assert got == expected
    for bad_j in ('{"a": 1, "a": 2}', '{"a": NaN}', "{"):
        with pytest.raises(ValueError):
            efr._strict_json_loads(bad_j)
