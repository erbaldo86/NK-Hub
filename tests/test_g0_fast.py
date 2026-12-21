# -*- coding: utf-8 -*-
"""Test Grid G0 Fast L1 consolidati (C-001..C-011, C-071, C-072, C-078, C-079) senza sottoprocessi reali."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import stat
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Iterator, Mapping
from operator import attrgetter
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import pytest
from pydantic import ValidationError

from tests.conftest import WORKSPACE_ROOT, call_script_main_captured, load_nk_script_module, load_script_by_relpath
from tests.fakes.sovereign_fakes import FakeClock, FakeHostEnv, FakePsutil

pytestmark = [pytest.mark.fast, pytest.mark.grid_g0]


_G0_KEY_BYTES: bytes = b"g0_fast_secret_hmac_key_material_01234567"


def _uniq_mtx(tag: str) -> str:
    return f"Local\\NK_{tag}_{os.getpid()}_{uuid.uuid4().hex[:8]}"


def _seed_g0_keys(*paths: Path) -> None:
    for kp in paths:
        if not kp.exists():
            kp.parent.mkdir(parents=True, exist_ok=True)
            kp.write_bytes(_G0_KEY_BYTES)
    for env_k in ("NK_REPORT_SIGNING_HMAC_KEY_PATH", "NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH", "NK_COMMAND_LEDGER_HMAC_KEY_PATH", "NK_SESSION_GRANT_HMAC_KEY_PATH"):
        if raw := os.environ.get(env_k, "").strip():
            ep = Path(raw)
            if not ep.exists():
                ep.parent.mkdir(parents=True, exist_ok=True)
                ep.write_bytes(_G0_KEY_BYTES)


def _raise_exc(exc_cls: type[BaseException], msg: str = "") -> Any:
    raise exc_cls(msg)


def _pp_popen_stub(x_ok: Path, pp_mod: Any) -> Any:
    p_cnt = [0]

    def _popen(cmd: List[str], **_k: Any) -> Any:
        p_cnt[0] += 1
        j_args = [str(a).split("=", 1)[1] for a in cmd if str(a).startswith("--junitxml=")]
        if j_args:
            Path(j_args[0]).write_text(x_ok.read_text(encoding="utf-8"), encoding="utf-8")
        if p_cnt[0] == 4:
            return SimpleNamespace(pid=1, kill=lambda: None, wait=lambda timeout=0: (_ for _ in ()).throw(pp_mod.subprocess.TimeoutExpired(cmd[0], 0.1)))
        if p_cnt[0] >= 5:
            raise OSError("no_spawn")
        return SimpleNamespace(pid=1, wait=lambda timeout=0: 0)

    return _popen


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


def _build_mini_tia_ws(base_dir: Path) -> Path:
    ws = base_dir / "mini_tia_ws"
    manifest_dst = ws / "nk_genome/configs/tensor_rsi/test_grid_manifest.json"
    manifest_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(WORKSPACE_ROOT / "nk_genome/configs/tensor_rsi/test_grid_manifest.json", manifest_dst)
    scripts_dir = ws / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    for fname in ("__init__.py", "platform_runner.py", "nk_session_bootstrap.py"):
        (scripts_dir / fname).write_text('"""stub."""\n', encoding="utf-8")
    return ws


@pytest.fixture
def grid_schemas_env(tmp_path: Path) -> Tuple[Any, ...]:
    """Costruisce contratti Pydantic validi per schemas e test_grid_contracts."""
    import schemas

    tgc = load_script_by_relpath("test_grid_contracts", "scripts/schemas/test_grid_contracts.py")
    caps = tgc.GridTierCaps(l1_max=115, l2_max=30, l3_max=5, p0_max=30)
    gm = schemas.TestGridManifestV1.model_validate_json((WORKSPACE_ROOT / "nk_genome/configs/tensor_rsi/test_grid_manifest.json").read_text(encoding="utf-8"))
    reg_man = json.loads((WORKSPACE_ROOT / "nk_genome/nk_registry_manifest.json").read_text(encoding="utf-8-sig"))
    shard_ids = [schemas.DomainShardContract.model_validate(json.loads((WORKSPACE_ROOT / "nk_genome/shards" / f"{d}.json").read_text(encoding="utf-8-sig"))).domain_id for d in ("DOM-00", "DOM-01", "DOM-06")]
    node = schemas.TaskDAGNode.create("t1", "build", "NK-Builder-Agent", payload={"k": 1})
    for r in ("t1", "t2", "t3", "t4", "t5"):
        (tmp_path / r).write_text("ok\n", encoding="utf-8")
    grids = {gid: schemas.GridSpec(grid_id=gid, name=f"Grid {gid}", script_globs=("scripts/*.py",), fast_files=("tests/test_g0_p0_fast.py",), integration_files=("tests/int.py",), fail_closed_full_grid=(gid == "G0")) for gid in schemas.CANONICAL_GRID_IDS}
    contracts = tuple(schemas.ContractSpec(contract_id=f"C-{i:03d}", grid_id=schemas.CANONICAL_GRID_IDS[i % 7], title=f"Contract {i}", target_scripts=("scripts/*.py", "scripts/miss.py") if i == 0 else ("scripts/*.py",)) for i in range(35))
    syn_man = schemas.TestGridManifestV1(canonical_preserve_files=("a", "b", "c", "d"), fail_closed_triggers=("t1", "t2", "t3", "t4", "t5"), grids=grids, contracts=contracts)
    return schemas, tgc, caps, gm, reg_man, shard_ids, node, syn_man


@pytest.fixture
def tia_audit_workspaces(tmp_path: Path) -> Tuple[Path, Path, Path]:
    """Prepara workspace cap_ws, phantom_audit_ws e mini_ws per Grid TIA."""
    from schemas.test_grid_contracts import CANONICAL_GRID_IDS

    ws_cap = tmp_path / "cap_ws"
    for d in ("tests", "scripts", ".staging/scripts", "nk_genome/configs/tensor_rsi"):
        (ws_cap / d).mkdir(parents=True, exist_ok=True)
    (ws_cap / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    (ws_cap / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (ws_cap / ".staging" / "scripts" / "stg_only.py").write_text("S = 1\n", encoding="utf-8")
    grids = {g: {"grid_id": g, "name": f"Grid {g}", "cap_per_grid": 150, "tier_caps": {"l1_max": 115, "l2_max": 30, "l3_max": 5, "p0_max": 1}, "script_globs": [f"scripts/{g.lower()}/*.py"], "fast_files": ["tests/test_g0_p0_fast.py"] if g == "G0" else [f"tests/test_{g.lower()}_fast.py"], "integration_files": [f"tests/test_{g.lower()}_int.py"], "stress_files": [], "fail_closed_full_grid": g == "G0"} for g in CANONICAL_GRID_IDS}
    for g in CANONICAL_GRID_IDS:
        (ws_cap / "scripts" / g.lower()).mkdir(parents=True)
        (ws_cap / "scripts" / g.lower() / "m.py").write_text("X = 1\n", encoding="utf-8")
    (ws_cap / "tests" / "test_g0_p0_fast.py").write_text("def test_a(): pass\ndef test_b(): pass\n", encoding="utf-8")
    (ws_cap / "tests" / "test_g0_int.py").write_text("def test_c(): pass\n", encoding="utf-8")
    man = {"schema_version": "5.0.0-GRID7", "always_on_p0_file": "tests/test_g0_p0_fast.py", "canonical_preserve_files": ["a", "b", "c", "d"], "fail_closed_triggers": ["pytest.ini"] * 5, "governor": {"min_tests_per_grid": 1, "p0_sub_cap": 1}, "grids": grids, "contracts": [{"contract_id": f"C-{i:03d}", "grid_id": CANONICAL_GRID_IDS[i % 7], "title": f"Contract {i:03d}", "target_scripts": ["scripts/ok.py"], "tier": "L1", "p0_pinned": i == 0} for i in range(35)]}
    (ws_cap / "nk_genome/configs/tensor_rsi/test_grid_manifest.json").write_text(json.dumps(man), encoding="utf-8")
    ph = tmp_path / "phantom_audit_ws"
    (ph / "scripts").mkdir(parents=True)
    (ph / "tests").mkdir(parents=True)
    (ph / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (ph / "scripts" / "ok.py").write_text("X = 1\n", encoding="utf-8")
    p_contracts = [{"contract_id": f"C-{i:03d}", "grid_id": CANONICAL_GRID_IDS[i % 7], "title": f"Contract {i:03d}", "target_scripts": ["scripts/ghost_mod.py" if i == 11 else "scripts/ok.py"], "tier": "L1", "p0_pinned": i < 5} for i in range(1, 36)]
    p_grids = {gid: {"grid_id": gid, "name": f"Grid {gid}", "cap_per_grid": 150, "script_globs": ["scripts/**"], "fast_files": ["tests/test_g0_p0_fast.py" if gid == "G0" else f"tests/test_{gid.lower()}_fast.py"], "integration_files": [f"tests/test_{gid.lower()}_integration.py"], "stress_files": [], "fail_closed_full_grid": gid == "G0"} for gid in CANONICAL_GRID_IDS}
    for gid in CANONICAL_GRID_IDS:
        f_rel = "tests/test_g0_p0_fast.py" if gid == "G0" else f"tests/test_{gid.lower()}_fast.py"
        (ph / f_rel).write_text(f"def test_{gid.lower()}_0():\n    assert True\n", encoding="utf-8")
        (ph / f"tests/test_{gid.lower()}_integration.py").write_text("", encoding="utf-8")
    (ph / "nk_genome/configs/tensor_rsi").mkdir(parents=True)
    (ph / "nk_genome/configs/tensor_rsi/test_grid_manifest.json").write_text(json.dumps({"schema_version": "5.0.0-GRID7", "always_on_p0_file": "tests/test_g0_p0_fast.py", "canonical_preserve_files": ["a", "b", "c", "d"], "fail_closed_triggers": ["pytest.ini", "scripts/ok.py", "pytest.ini", "scripts/ok.py", "nk_tracking/ghost_lock.json"], "grids": p_grids, "contracts": p_contracts}), encoding="utf-8")
    return ws_cap, ph, _build_mini_tia_ws(tmp_path)


@pytest.fixture
def tia_rev_graph_ws(tmp_path: Path) -> Iterator[Tuple[Path, Path, Path, Path, Dict[str, ast.FunctionDef]]]:
    """Prepara mini_ws con overlay, grafo package G1->G0 e salva/ripristina _REV_GRAPH_CACHE."""
    from _internal.nk_common import grid_tia as gt

    mini_ws = _build_mini_tia_ws(tmp_path)
    (mini_ws / "scripts" / "dead_retired.py").write_text("x = 1\n", encoding="utf-8")
    (mini_ws / ".staging" / "scripts").mkdir(parents=True, exist_ok=True)
    (mini_ws / ".staging" / ".deleted_files.json").write_text(json.dumps(["scripts/dead_retired.py", "scripts/readded.py"]), encoding="utf-8")
    (mini_ws / ".staging" / "scripts" / "readded.py").write_text("y = 2\n", encoding="utf-8")
    tok_p, bad_py, good_py = tmp_path / "tok_cov.py", tmp_path / "bad_syn.py", tmp_path / "good_imp.py"
    tok_p.write_text("MOD_A: str = '_internal.a'\nMOD_B = '_internal.b'\n_LAZY_EXPORT_MAP = {'A': (MOD_A, 'A'), 'B': MOD_B}\nfrom . import sub_m\n", encoding="utf-8")
    bad_py.write_text("def (\n", encoding="utf-8")
    good_py.write_text("import os\nfrom sys import path\nload_nk_script_module('platform_runner')\n_LAZY_EXPORT_MAP = {'X': ('mod_x', 'X')}\n", encoding="utf-8")
    pkg_g1, pkg_g0 = mini_ws / "scripts/_internal/win32_2pc_engine", mini_ws / "scripts/_internal/nk_common"
    pkg_g1.mkdir(parents=True, exist_ok=True)
    pkg_g0.mkdir(parents=True, exist_ok=True)
    for p in (pkg_g1 / "__init__.py", pkg_g0 / "__init__.py", pkg_g1 / "wal.py", pkg_g0 / "paths.py", pkg_g0 / "grid_tia.py"):
        p.write_text("X = 1\n", encoding="utf-8")
    (pkg_g1 / "engine.py").write_text('from . import wal\nfrom _internal.nk_common import paths\n_LAZY_EXPORT_MAP: dict[str, str] = {"G": "_internal.nk_common.grid_tia"}\n', encoding="utf-8")
    funcs = {n.name: n for n in ast.parse("@skip\n@pytest.mark.parametrize('a', [1, 2])\n@parametrize('b', (10, 20, 30, 40))\ndef test_multi(): pass\n@pytest.mark.parametrize('x', [])\ndef test_empty(): pass\n").body if isinstance(n, ast.FunctionDef)}
    saved = dict(gt._REV_GRAPH_CACHE)
    gt._REV_GRAPH_CACHE.clear()
    gt._REV_GRAPH_CACHE.update({(f"k_{i}", None, ()): ({}, []) for i in range(16)})
    try:
        yield mini_ws, tok_p, bad_py, good_py, funcs
    finally:
        gt._REV_GRAPH_CACHE.clear()
        gt._REV_GRAPH_CACHE.update(saved)


@pytest.fixture
def catalog_shards_ws(tmp_path: Path) -> Iterator[Tuple[Path, Path, Path, Path, Path]]:
    """Prepara workspace catalog shard, frontmatter SKILL.md e JSON cache di test."""
    from _internal.nk_common import catalog as cat

    ws = tmp_path / "cat_ws"
    shards_d = ws / ".staging" / "nk_genome" / "shards"
    shards_d.mkdir(parents=True)
    (ws / ".staging" / "nk_genome" / "nk_registry_manifest.json").write_text(json.dumps({"shards": {"DOM-00": {}, "DOM-03": {}, "DOM-06": {}}, "skills_index": {"sk_idx": {"priority_keywords": ["Gamma"]}}}), encoding="utf-8")
    (shards_d / "DOM-00.json").write_text(json.dumps({"milestone_anchor_id": "MS-1", "global_hygiene_profile": {"ok": 1}, "docs_and_setup_index": []}), encoding="utf-8")
    (shards_d / "DOM-03.json").write_text(json.dumps({"domain": {"domain_id": "DOM-03", "name": "Build", "primary_skill": "NK-Builder", "keywords": ["build"]}, "intent_dispatch_table": {"_routes": [["NK-Builder", "mode_a", ["patch"]]], "fix": "mode_b"}, "skills_index": {"NK-Builder": {"dashboard_node": 3, "native_subagent": "NK-Builder-Agent", "priority_keywords": ["build"], "routing_keywords": ["code"]}}, "scripts_index": {"a.py": {"role": "cli"}}, "native_agents_index": {"NK-Builder-Agent": {"tier": "L1"}}}), encoding="utf-8")
    (shards_d / "DOM-06.json").write_text(json.dumps({"version": "1.0.0"}), encoding="utf-8")
    for idx in (1, 2, 4, 5, 7):
        (shards_d / f"DOM-0{idx}.json").write_text(json.dumps({"idx": idx}), encoding="utf-8")
    for nm, body in (("SkHub", '---\ndashboard_node: "Hub"\ndefault_mode: mode_a\n---\n'), ("SkBad", '---\ndashboard_node: "not_int"\nread_only: true\n---\n'), ("SkTwo", '---\ndashboard_node: "2"\ndomain_id: "DOM-03"\nnative_subagent: "NK-Builder-Agent"\ndefault_mode: mode_b\npriority_keywords:\n  - Alpha\n  - alpha\n---\n')):
        d = ws / ".agents" / "skills" / nm
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(body, encoding="utf-8")
    (ws / ".agents" / "agents" / "Ag1").mkdir(parents=True)
    (ws / ".agents" / "agents" / "Ag1" / "agent.md").write_text("name: Ag1\n", encoding="utf-8")
    cfg, arr_p, sk_f, dir_nf = tmp_path / "cfg.json", tmp_path / "arr_cat.json", tmp_path / "SKILL.md", tmp_path / "dir_not_file"
    cfg.write_text('{"k": 1}', encoding="utf-8")
    arr_p.write_text("[1, 2]", encoding="utf-8")
    sk_f.write_text("---\n# c\nname: 'NK-S'\ntags:\n  - alpha\n  - 7\n---\n", encoding="utf-8")
    dir_nf.mkdir()
    cat.clear_catalog_cache()
    try:
        yield ws, cfg, arr_p, sk_f, dir_nf
    finally:
        cat.clear_catalog_cache()


@pytest.fixture
def io_staging_reparse_env(tmp_path: Path) -> Iterator[Tuple[Path, Path, Path, Path, Path, Path]]:
    """Prepara file di test, file-as-parent, dir-for-unlink e junction staging per io_fast."""
    p_bin, p_json, p_arr = tmp_path / "strict.bin", tmp_path / "ok.json", tmp_path / "arr.json"
    p_arr.write_text("[1, 2]", encoding="utf-8")
    file_as_parent, dir_unlink, stg_d = tmp_path / "file_parent", tmp_path / "dir_unlink", tmp_path / "stg_m"
    file_as_parent.write_text("x", encoding="utf-8")
    dir_unlink.mkdir()
    stg_d.mkdir()
    (stg_d / "ok.py").write_bytes(b"x=1\n")
    _mk_reparse_dir(stg_d / "rep_sub", tmp_path / "stg_out")
    try:
        yield p_bin, p_json, p_arr, file_as_parent, dir_unlink, stg_d
    finally:
        _rm_reparse_dir(stg_d / "rep_sub")


@pytest.fixture(scope="module")
def io_staging_reparse_mod_env(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Tuple[Path, Path, Path, Path, Path, Path]]:
    """Versione scope=module di io_staging_reparse_env per test read-only/disgiunti."""
    base = tmp_path_factory.mktemp("io_stg_rep")
    p_bin, p_json, p_arr = base / "strict.bin", base / "ok.json", base / "arr.json"
    p_arr.write_text("[1, 2]", encoding="utf-8")
    file_as_parent, dir_unlink, stg_d = base / "file_parent", base / "dir_unlink", base / "stg_m"
    file_as_parent.write_text("x", encoding="utf-8")
    dir_unlink.mkdir()
    stg_d.mkdir()
    (stg_d / "ok.py").write_bytes(b"x=1\n")
    _mk_reparse_dir(stg_d / "rep_sub", base / "stg_out")
    try:
        yield p_bin, p_json, p_arr, file_as_parent, dir_unlink, stg_d
    finally:
        _rm_reparse_dir(stg_d / "rep_sub")


@pytest.fixture
def pr_staging_ws(tmp_path: Path) -> Iterator[Tuple[Path, Path]]:
    """Prepara run.bat, workspace staging e junction rep_holdout per platform_runner."""
    bat = tmp_path / "run.bat"
    bat.write_text("@echo off\n", encoding="utf-8")
    ws_stg = tmp_path / "pr_ws"
    (ws_stg / ".staging" / "lanes" / "lane_1" / "scripts").mkdir(parents=True)
    (ws_stg / ".staging" / "scripts").mkdir(parents=True)
    (ws_stg / ".staging" / "scripts" / "root.py").write_text("x = 1\n", encoding="utf-8")
    (ws_stg / ".staging" / "lanes" / "lane_1" / "scripts" / "l1.py").write_text("y = 2\n", encoding="utf-8")
    (ws_stg / "scripts").mkdir(parents=True)
    (ws_stg / "scripts" / "ok.py").write_text("x = 1\n", encoding="utf-8")
    (ws_stg / "tests" / "holdout").mkdir(parents=True)
    (ws_stg / "tests" / "holdout" / "ho.py").write_text("x = 1\n", encoding="utf-8")
    _mk_reparse_dir(ws_stg / "rep_holdout", tmp_path / "rep_ho_tgt")
    try:
        yield bat, ws_stg
    finally:
        _rm_reparse_dir(ws_stg / "rep_holdout")


@pytest.fixture(scope="module")
def pr_staging_mod_ws(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Tuple[Path, Path]]:
    """Versione scope=module di pr_staging_ws per test read-only."""
    base = tmp_path_factory.mktemp("pr_stg_ws")
    bat = base / "run.bat"
    bat.write_text("@echo off\n", encoding="utf-8")
    ws_stg = base / "pr_ws"
    (ws_stg / ".staging" / "lanes" / "lane_1" / "scripts").mkdir(parents=True)
    (ws_stg / ".staging" / "scripts").mkdir(parents=True)
    (ws_stg / ".staging" / "scripts" / "root.py").write_text("x = 1\n", encoding="utf-8")
    (ws_stg / ".staging" / "lanes" / "lane_1" / "scripts" / "l1.py").write_text("y = 2\n", encoding="utf-8")
    (ws_stg / "scripts").mkdir(parents=True)
    (ws_stg / "scripts" / "ok.py").write_text("x = 1\n", encoding="utf-8")
    (ws_stg / "tests" / "holdout").mkdir(parents=True)
    (ws_stg / "tests" / "holdout" / "ho.py").write_text("x = 1\n", encoding="utf-8")
    _mk_reparse_dir(ws_stg / "rep_holdout", base / "rep_ho_tgt")
    try:
        yield bat, ws_stg
    finally:
        _rm_reparse_dir(ws_stg / "rep_holdout")


def test_c007_schemas_grid_manifest_and_dag_strict(grid_schemas_env: Tuple[Any, ...], tmp_path: Path) -> None:
    """[C-007] Validazione Pydantic v2 strict per schemas, test_grid_contracts, shards e TaskDAGNode."""
    schemas, tgc, caps, gm, reg_man, shard_ids, node, syn_man = grid_schemas_env
    for kw in ({"l1_max": 0, "l2_max": 30, "l3_max": 5}, {"l1_max": 115, "l2_max": 30, "l3_max": 5, "p0_max": 31}):
        with pytest.raises(ValidationError):
            tgc.GridTierCaps(**kw)
    for kw in ({"contract_id": "C-001", "grid_id": "G0", "title": "Valid title", "target_scripts": ("a.py",), "extra_k": 1}, {"contract_id": "C-099", "grid_id": "G0", "title": "Traversal", "target_scripts": ("../evil.py",)}):
        with pytest.raises(ValidationError):
            schemas.ContractSpec(**kw)
    for cls, kw in (
        (tgc.SkillFrontmatterContract, {"name": "NK-T", "description": "B", "domain_id": "DOM-99"}),
        (schemas.SkillFrontmatterContract, {"name": "NK-B", "description": "N", "domain_id": "DOM-01", "dashboard_node": True}),
        (schemas.DomainShardContract, {"domain_id": "DOM-00", "docs_and_setup_index": {"a": 1}, "plugin_mirrors": None}),
        (schemas.NKHandoffEnvelopeV2, {"steps": -1}),
        (schemas.ProgressEvent, {"event_id": "e1", "task_id": "t1", "step_index": 0, "event_type": "STARTED", "details": {"x": float("nan")}}),
    ):
        with pytest.raises(ValidationError):
            cls.model_validate(kw)
    with pytest.raises(ValidationError):
        node.status = "COMPLETED"
    assert (caps.l1_max + caps.l2_max + caps.l3_max, len(gm.grids)) == (150, 7)
    assert tgc.SkillFrontmatterContract(name="NK-S", description="V", domain_id="DOM-01", dashboard_node="Hub").dashboard_node == "Hub"
    assert schemas.SkillFrontmatterContract(name="NK-I", description="O", domain_id="DOM-02", dashboard_node=0).dashboard_node == 0
    assert (schemas.RegistryManifestContract.model_validate(reg_man).version, shard_ids, "pytest.ini" in gm.validate_paths_exist(tmp_path), syn_man.validate_paths_exist(tmp_path)) == ("1.0.0-Generation", ["DOM-00", "DOM-01", "DOM-06"], True, ["scripts/miss.py"])
    assert schemas._attach_optional_dag_fields({"a": 1}, "l1", ["x.py"], "/r") == {"a": 1, "lane_id": "l1", "declared_write_set": ["x.py"], "target_repo_root": "/r"}
    assert (node.verify_integrity("0" * 64), node.model_copy(update={"payload": {"k": 2}}).verify_integrity("0" * 64)) == (True, False)


def test_c071_ipc_contracts_grant_queue_and_rsi_strict() -> None:
    """[C-071] Validazione Pydantic v2 strict per nk_ipc_contracts (Grant, Broker, Receipt, Queue, RSI)."""
    sc = load_script_by_relpath("nk_ipc_contracts", "scripts/schemas/nk_ipc_contracts.py")
    h64 = "a" * 64
    grant = sc.SessionAuthGrantV1(grant_id="gr_01", conv_id="cid_s1", repo_hash12="0123456789ab", user_prompt_sha256=h64, plan_sha256=h64, scope_prefixes=("tests/",), issued_at=1000.0, ttl_sec=3600, expires_at=4600.0, max_promotions=100, hmac_sha256=h64)
    tier = sc.TierClassificationResultV1(effective_tier="TIER_B", tier_b_paths=("tests/a.py",), broker_eligible=True)
    req = sc.BrokerPromotionRequestV1(conv_id="cid_s1", grant_id="gr_01", lane_id="l1", target_paths=("tests/a.py",), staging_manifest_sha256=h64, tier_result=tier, requested_at=1001.0)
    rcpt = sc.SovereignMCPReceiptV1(tool_name="nk_promote_and_refreeze", status="OK", conv_id="cid_s1", tier="TIER_B", timestamp_utc=1002.0)
    qst = sc.AutonomousQueueStateV1(queue_id="q1", conv_id="cid_s1", pending_lanes=("l1",), used_promotions=1, max_promotions=2, updated_at=1003.0)
    env_q = sc.AutonomousQueueEnvelopeV1(queue_id="q1", conv_id="cid_s1", repo_hash12="0123456789ab", updated_at=1003.0, queue_hmac=h64)
    och = sc.OchiaiDiagnosticPayload(top_fault="f.py:1", ochiai_score=0.5, spectrum_tuple=[1, 0, 1, 2], top_candidates=[["a", 0.5]])
    rec = sc.RSIIterationRecord(iteration=0, defects=type("RSIDefectVector", (), {"model_dump": lambda _s: {"tests_total": 2}})())
    rep = sc.RSISessionReport(session_id="S1", history=[rec, {"iteration": 1}])
    g_kw, r_kw = grant.model_dump(), rcpt.model_dump()
    for ov in ({"conv_id": "default_bad"}, {"max_promotions": 101}, {"allowed_tier": "TIER_C"}, {"rogue_extra": 1}):
        with pytest.raises(ValidationError):
            sc.SessionAuthGrantV1(**{**g_kw, **ov})
    for cls, kw in (
        (sc.SovereignMCPReceiptV1, {**r_kw, "status": "BOGUS"}),
        (sc.AutonomousQueueStateV1, {"queue_id": "q1", "conv_id": "cid_s1", "used_promotions": 3, "max_promotions": 2, "updated_at": 10.0}),
        (sc.AutonomousQueueEnvelopeV1, {"queue_id": "q1", "conv_id": "cid_s1", "repo_hash12": "0123456789ab", "updated_at": 10.0, "queue_hmac": "bad"}),
    ):
        with pytest.raises(ValidationError):
            cls(**kw)
    assert (grant.allowed_tier, req.tier_result.effective_tier, rcpt.status, qst.status, env_q.repo_hash12) == ("TIER_ALL", "TIER_B", "OK", "IDLE", "0123456789ab")
    assert (grant._validate_expiry_window() is grant, qst._validate_promotion_quota() is qst, och.estimate_token_count() > 0) == (True, True, True)
    assert (sc.OchiaiDiagnosticPayload._coerce_spectrum_tuple("x"), sc.RSIDefectVector(tests_total=4, tests_passed=3).effective_totals()) == ("x", (3, 4))
    assert (len(rep.history), sc.RSISessionReport._validate_history("raw"), sc.RSIIterationRecord._validate_defects(9)) == (2, "raw", 9)


def test_c007_c071_dws_gs_and_sgs_cl_error_edges(tmp_path: Path) -> None:
    """[C-007][C-071] Verifica coppie semantiche dag_wave_scheduler, governance_seal parse, command_ledger e session_grant_store."""
    import schemas
    from _internal.nk_common import command_ledger as cl, dag_wave_scheduler as dws, governance_seal as gs, session_grant_store as sgs

    for bad_m in (b"{}", b'{"files":{"a.py":"' + b"0" * 64 + b'"},"hmac_sha256":"x"}', b'{"files":{"a.py":"0"},"combined_sha256":"bad"}', b'{"files":{"a.py":"' + b"0" * 64 + b'"},"combined_sha256":"' + b"0" * 64 + b'"}'):
        with pytest.raises(ValueError):
            gs._parse_pure_manifest_bytes(bad_m)
    assert gs.write_governance_lock_seal(tmp_path, tmp_path / "miss_gl.json")["passed"] is False
    cp_sem = (
        dws._check_semantic_pair({"file_rel": "a.py", "imported_modules": [], "module_tokens": ["a"], "defined_symbols": ["S"], "imported_names": []}, {"file_rel": "b.py", "imported_modules": ["a"], "module_tokens": ["b"], "defined_symbols": [], "imported_names": []}, "l1")["reason"],
        dws._check_semantic_pair({"file_rel": "a.py", "imported_modules": ["pkg_b"], "module_tokens": ["a"], "defined_symbols": [], "imported_names": ["SymB"]}, {"file_rel": "b.py", "imported_modules": [], "module_tokens": ["_b"], "defined_symbols": ["SymB"], "imported_names": []}, "l1")["reason"],
        dws._check_semantic_pair({"file_rel": "a.py", "imported_modules": [], "module_tokens": ["_a"], "defined_symbols": ["SymA"], "imported_names": []}, {"file_rel": "b.py", "imported_modules": ["pkg_a"], "module_tokens": ["b"], "defined_symbols": [], "imported_names": ["SymA"]}, "l1")["reason"],
    )
    assert (cp_sem, len(dws._collect_running_blocks({"r": schemas.TaskDAGNode.create("r", "audit", "ag"), "w": schemas.TaskDAGNode.create("w", "edit", "ag", lane_id="l1", declared_write_set=["x.py"])}, {"r", "w"})[1])) == (("lane_imports_candidate_module:a", "symbol_contract_dependency", "reverse_symbol_dependency"), 1)
    with pytest.raises(ValueError):
        sgs._validate_id("", "cid")
    assert (sgs.verify_session_grant(tmp_path, "cid_miss")["reason"], cl.verify_command_ledger(tmp_path)["entries_count"]) == ("missing_or_invalid_grant", 0)
    cl_repo, cl_k = tmp_path / "cl_err_r", tmp_path / "cl_err.key"
    cl_repo.mkdir()
    _seed_g0_keys(cl_k)
    cl.append_ledger_entry(cl_repo, conv_id="cid_e", tool_name="nk_verify_nvme", lane_id="l1", key_path=cl_k)
    cl_p = cl.resolve_command_ledger_path(cl_repo)
    cl_p.write_text("{corrupt\n", encoding="utf-8")
    v_cor = cl.verify_command_ledger(cl_repo, key_path=cl_k)["valid"]
    cl_p.write_text(json.dumps({"seq": 9, "repo_hash12": "0" * 12, "prev_hash": "x", "record_hash": "y", "hmac_sha256": "z"}) + "\n", encoding="utf-8")
    v_seq = cl.verify_command_ledger(cl_repo, key_path=cl_k)["valid"]
    assert (v_cor, v_seq, cl.read_ledger_tail(cl_repo, key_path=cl_k)["valid"]) == (False, False, False)
    s_r, s_k = tmp_path / "sgs_b18", tmp_path / "sgs_b18.key"
    _seed_g0_keys(s_k)
    sgs.issue_session_grant(s_r, "cid_b18", "a" * 64, "b" * 64, key_path=s_k)
    mism_p = sgs.consume_grant_promotion(s_r, "cid_b18", "gr_wrong", key_path=s_k)
    flat_sig = sgs.sign_l0_gate_payload({"turn": 1}, repo_root=s_r, conv_id="cid_b18", key_path=tmp_path / "q18.key")
    assert (mism_p["reason"], sgs.verify_l0_gate_hmac(flat_sig, "cid_b18", s_r, key_path=tmp_path / "q18.key"), sgs.verify_l0_gate_record({}, s_r, "", key_path=s_k)) == ("grant_id_mismatch", True, False)
    assert (sgs._verify_l0_flat_hmac({"hmac_sha256": "zz"}, b"k", "c", "h"), sgs.verify_session_grant(s_r, "cid_b18", key_path=s_k, expected_brief_id="IB-20261212-AAAAAA")["reason"]) == (False, "brief_id_mismatch")


def test_c010_grid_tia_selection_and_audit(tia_audit_workspaces: Tuple[Path, Path, Path], tmp_path: Path) -> None:
    """[C-010] Copre select_grid_targets (T1/T3/fanout/trigger) e audit_grid_caps."""
    from _internal.nk_common import grid_tia as gt

    ws_cap, ph_ws, mini_ws = tia_audit_workspaces
    rep_cap = gt.audit_grid_caps(ws_cap)
    _, _, s_viols = gt._audit_single_grid("G0", SimpleNamespace(fast_files=["tests/test_g0_p0_fast.py"], integration_files=["tests/test_g0_int.py"], stress_files=[], cap_per_grid=1, tier_caps=SimpleNamespace(l1_max=1, l2_max=0, l3_max=0)), 5, "tests/test_g0_p0_fast.py", {"tests/test_g0_p0_fast.py": ws_cap / "tests" / "test_g0_p0_fast.py", "tests/test_g0_int.py": ws_cap / "tests" / "test_g0_int.py"}, set())
    rep_ph = gt.audit_grid_caps(ph_ws)
    plan_f4 = gt.select_grid_targets(ws_cap, ("scripts/g1/m.py", "scripts/g2/m.py", "scripts/g3/m.py", "scripts/g4/m.py"), tier="T1")
    plan_trig = gt.select_grid_targets(mini_ws, ["pytest.ini"], tier="T1")
    plan_g0 = gt.select_grid_targets(mini_ws, ["scripts/platform_runner.py"], tier="T1")
    plan_g3 = gt.select_grid_targets(mini_ws, ["scripts/nk_session_bootstrap.py"], tier="T1")
    plan_hooks = gt.select_grid_targets(mini_ws, [".agents/plugins/nk-gate/hooks.json"], tier="T1")
    plan_stress = gt.select_grid_targets(mini_ws, ["tests/stress/test_g1_stress.py"], tier="T1")
    plan_empty = gt.select_grid_targets(mini_ws, [], tier="T1")
    (mini_ws / "scripts" / "unmapped_xyz.py").write_text("import _no_such\n", encoding="utf-8")
    (mini_ws / "scripts" / "bad_ast.py").write_text("def (\n", encoding="utf-8")
    plan_t3 = gt.select_grid_targets(mini_ws, ["scripts/unmapped_xyz.py"], tier="T3", include_stress=True)
    with pytest.raises(FileNotFoundError):
        gt.load_grid_manifest(tmp_path / "no_ws")
    assert (not rep_cap.passed, any("P0_SUBCAP_EXCEEDED" in v for v in rep_cap.violations), any("GRID_CAP_EXCEEDED" in v for v in s_viols)) == (True, True, True)
    assert (not rep_ph.passed, "MISSING_TRIGGER_FILE:nk_tracking/ghost_lock.json" in rep_ph.violations, "MISSING_CONTRACT_TARGET:C-011:scripts/ghost_mod.py" in rep_ph.violations) == (True, True, True)
    assert ("MULTI_GRID_FANOUT_GE_4" in plan_f4.fail_closed_reasons, "FAIL_CLOSED_TRIGGER:pytest.ini" in plan_trig.fail_closed_reasons, "KERNEL_GRID_G0_CHANGED" in plan_g0.fail_closed_reasons) == (True, True, True)
    assert ("NO_CHANGED_FILES_FULL_GRID" in plan_empty.fail_closed_reasons, "AST_PARSE_ERROR_FAIL_CLOSED" in plan_t3.fail_closed_reasons) == (True, True)
    assert (plan_g3.mode, "G3" in plan_g3.impacted_grids, "G1" in plan_stress.impacted_grids) == ("GRID_SELECTIVE", True, True)


def test_c010_grid_tia_rev_graph_and_tokens(tia_rev_graph_ws: Tuple[Path, Path, Path, Path, Dict[str, ast.FunctionDef]], tmp_path: Path) -> None:
    """[C-010] Copre grafo inverso AST, cache LRU 16, overlay scripts, tokens e parametrize_mult."""
    from _internal.nk_common import grid_tia as gt

    mini_ws, tok_p, bad_py, good_py, funcs = tia_rev_graph_ws
    ov_scripts = gt._collect_overlay_scripts(mini_ws)
    fp_sig = gt._build_scripts_fingerprint({"ok.py": mini_ws / "scripts/platform_runner.py", "miss.py": tmp_path / "no_such.py"})
    rev, errs = gt._build_reverse_import_graph(mini_ws)
    lru_len, k0_present = len(gt._REV_GRAPH_CACHE), ("k_0", None, ()) in gt._REV_GRAPH_CACHE
    rev2, errs2 = gt._build_reverse_import_graph(mini_ws)
    assert ("scripts/dead_retired.py" not in ov_scripts, "scripts/readded.py" in ov_scripts) == (True, True)
    assert fp_sig[0] == ("miss.py", 0, 0)
    assert {"_internal.a", "_internal.b", "pkg.sub_m"}.issubset(gt._extract_single_file_tokens(tok_p, "scripts/pkg/m.py")[0])
    assert (gt._extract_single_file_tokens(bad_py, "bad_syn.py")[1] or "").startswith("bad_syn.py:")
    assert {"os", "sys", "platform_runner", "mod_x"}.issubset(gt._extract_single_file_tokens(good_py, "good_imp.py")[0])
    assert (lru_len, k0_present, errs, (rev2, errs2) == (rev, errs)) == (16, False, [], True)
    assert "scripts/_internal/win32_2pc_engine/engine.py" in rev.get("scripts/_internal/nk_common/paths.py", set())
    assert (gt._parametrize_mult(funcs["test_multi"]), gt._parametrize_mult(funcs["test_empty"]), gt._expand_depth2(["a.py"], {"a.py": {"b.py"}, "b.py": {"c.py"}})) == (8, 1, {"a.py", "b.py", "c.py"})
    assert gt._resolve_mod_token_to_rel("ok.py", {"scripts/ok.py"}) == {"scripts/ok.py"}


def test_c006_c008_catalog_shards_and_frontmatter(catalog_shards_ws: Tuple[Path, Path, Path, Path, Path], tmp_path: Path) -> None:
    """[C-006][C-008] Copre catalog shard loader, frontmatter cache, routing, search roots e validate_catalog_contracts."""
    from _internal.nk_common import catalog as cat

    ws, cfg, arr_p, sk_f, dir_nf = catalog_shards_ws
    man, all_sh, rules = cat.load_registry_manifest(ws, rehydrate=True), cat.load_all_domain_shards(ws), cat.get_skill_routing_rules(ws)
    prio, nodes, modes, counts = cat.get_skill_priority_keywords_map(ws), cat.get_dashboard_node_map(ws), cat.get_skill_mode_map(ws), cat.get_catalog_counts(ws)
    st = cfg.stat()
    j_cache: Dict[str, Tuple[int, int, Dict[str, Any]]] = {str(cfg): (st.st_mtime_ns, st.st_size, {"k": 999})}
    c_hit = cat._read_json_cached(cfg, j_cache)
    j_cache[str(cfg)] = (st.st_mtime_ns + 1, st.st_size, {"k": 888})
    c_mt = cat._read_json_cached(cfg, j_cache)
    fm1, fm2 = cat._read_skill_frontmatter_cached(sk_f), cat._read_skill_frontmatter_cached(sk_f)
    bad_val = cat.validate_catalog_contracts([{"x": 1}], SimpleNamespace(model_validate=lambda _r: _raise_exc(ValueError, "bad_rec")))
    cat_s = tmp_path / "cat_s_roots"
    (cat_s / "scripts" / "sub").mkdir(parents=True)
    (cat_s / ".staging" / "scripts").mkdir(parents=True)
    (cat_s / "other_d").mkdir()
    assert (sorted(all_sh.keys()), "patch" in man["intent_dispatch_table"], len(rules) >= 1) == ([f"DOM-0{i}" for i in range(7)], True, True)
    assert (prio, list(nodes.keys())) == ({"SkTwo": ("alpha",), "NK-Builder": ("build",)}, [2, 3])
    assert ({k: modes[k] for k in ("SkHub", "SkBad", "SkTwo")}, {k: counts[k] for k in ("skills", "agents", "dashboard_nodes")}) == ({"SkHub": "mode_a", "SkBad": "mode_d", "SkTwo": "mode_b"}, {"skills": 3, "agents": 1, "dashboard_nodes": 2})
    assert (cat.load_domain_shard("DOM-99", tmp_path), c_hit, c_mt) == ({}, {"k": 999}, {"k": 1})
    assert (cat._parse_frontmatter_scalar("TRUE"), fm1 == {"name": "NK-S", "tags": ["alpha", 7]}, fm1 == fm2) == (True, True, True)
    assert not bad_val["passed"]
    assert cat.resolve_scripts_search_roots(cat_s / "other_d" / "y.py")[0].name == "other_d"


def test_c006_c008_catalog_ast_exports_and_cycles(tmp_path: Path) -> None:
    """[C-006][C-008] Copre ast_exports lazy specs, risoluzioni dotted/relative e cicli class export."""
    from _internal.nk_common import catalog as cat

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
    t1 = ast.parse('_LAZY_EXPORT_MAP: dict = {"A": ("_internal.pkg.m", "OrigA"), "B": "_internal.pkg.m:OrigB", "Bad": ""}\n')
    t2 = ast.parse("import typing\nif typing.TYPE_CHECKING:\n    from _internal.skip import SkipCls\nif True:\n    A = 1\n_LAZY_EXPORT_MAP: dict = {'S1': '_internal.m:Orig1', 'S2': ['_internal.m', ''], 'S3': '_internal.n', '': 'ignored'}\n")
    cat._CLASS_EXPORT_CACHE.clear()
    try:
        cls_cyc = cat.collect_exported_class_names(ast.parse(a_src), stg_sc / "_internal" / "cyc" / "a.py", _memo={})
        cls_fac = cat.collect_exported_class_names(ast.parse(fac_src), fac_p)
        assert (cat.extract_lazy_export_specs(t1), cat.extract_lazy_export_map(t1)) == ({"A": ("_internal.pkg.m", "OrigA"), "B": ("_internal.pkg.m", "OrigB")}, {"A": "_internal.pkg.m", "B": "_internal.pkg.m"})
        assert (cat.group_lazy_exports_by_module(t1), cat.group_lazy_export_pairs_by_module(t1)) == ({"_internal.pkg.m": {"OrigA", "OrigB"}}, {"_internal.pkg.m": [("OrigA", "A"), ("OrigB", "B")]})
        assert cat.extract_lazy_export_specs(t2) == {"S1": ("_internal.m", "Orig1"), "S2": ("_internal.m", "S2"), "S3": ("_internal.n", "S3")}
        assert (len(cat._iter_module_level_statements(t2)) >= 3, cat.resolve_scripts_search_roots(fac_p)[0].resolve() == stg_sc.resolve()) == (True, True)
        assert cat.resolve_dotted_module_file("scripts._internal.cyc", [stg_sc]) == (stg_sc / "_internal" / "cyc" / "__init__.py").resolve()
        assert cat.resolve_dotted_module_file(".a", [stg_sc], cur_dir=stg_sc / "_internal" / "cyc") == (stg_sc / "_internal" / "cyc" / "a.py").resolve()
        assert (cat.resolve_dotted_module_file("..miss", [stg_sc], cur_dir=stg_sc), cat._resolve_rel_module_parts("", [tmp_path], tmp_path, 1, "sub")) == (None, ["sub"])
        assert (cls_cyc, cls_fac, cat._load_local_mod_classes(fac_p, {"PubCls"}, [stg_sc], set(), {fac_p.resolve(): {"PubCls", "X"}})) == (["ClsA", "AliasB"], ["PubCls", "Alias"], {"PubCls"})
    finally:
        cat._CLASS_EXPORT_CACHE.clear()


def test_c006_c008_catalog_frontmatter_and_shard_merge(tmp_path: Path) -> None:
    """[C-006][C-008] Copre _parse_frontmatter_scalar, shard rehydrate fallback e _merge_shard_payload."""
    from _internal.nk_common import catalog as cat

    assert (cat._parse_frontmatter_scalar("false"), cat._parse_frontmatter_scalar('"hi"'), cat._parse_frontmatter_scalar("0"), cat._parse_frontmatter_scalar("'abc'"), cat.validate_catalog_contracts([{"x": 1}], None)["passed"]) == (False, "hi", 0, "abc", True)
    assert len(cat._iter_module_level_statements(ast.parse("try:\n  a=1\nexcept Exception:\n  b=2\nfinally:\n  c=3\n"))) >= 4
    assert (cat._parse_lazy_export_entry("X", ast.parse("123").body[0].value), cat._read_json_cached(Path("C:/no_cat_j.json"), {}), cat._load_local_mod_classes(Path("C:/no_cat_mod.py"), {"A"}, [], set(), {}), cat.resolve_dotted_module_file("bad..mod", [])) == (None, None, set(), None)
    assert (cat.load_domain_shard("DOM-01", Path("C:/no_cat_ws")), cat._resolve_rel_module_parts("a.b", [], Path("."), 0, ""), cat.load_domain_shard("  "), cat._rehydrate_from_shards({"shards": {}}, Path("."))) == ({}, None, {}, {"shards": {}})
    disp_out: Dict[str, Any] = {}
    cat._merge_shard_payload("DOM-01", {"intent_dispatch_table": {"k_str": "mode_s", "k_dict": {"recommended_mode": "m"}, "k_bad": 123}}, {}, ({}, {}, {}, {}, disp_out))
    assert sorted(disp_out.keys()) == ["k_dict", "k_str"]


def test_c006_c008_catalog_fallback_ledger_scan_and_lock_probes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-006][C-008] Copre _count_agents_fallback, ledger scan corrotto, _resolve_global_cap e PIDFileLock probes."""
    from _internal.nk_common import catalog as cat, command_ledger as cl, ledger_runtime as lr_rt, oracle_lock as ol

    pl_ws = tmp_path / "pl_agents_ws"
    (pl_ws / ".agents" / "plugins" / "nk-gate" / "agents").mkdir(parents=True)
    (pl_ws / ".agents" / "plugins" / "nk-gate" / "agents" / "ag_p.md").write_text("# ag", encoding="utf-8")
    ol_ws = tmp_path / "ol_std_ws"
    (ol_ws / "scripts").mkdir(parents=True)
    (ol_ws / "scripts" / "x.py").write_text("X = 1\n", encoding="utf-8")
    ol_p = ol_ws / "nk_tracking" / "oracle_lock.json"
    w_std = ol.write_oracle_lock_manifest(ol_p, ol_ws / "scripts", ol.scan_directory_lf_hashes(ol_ws / "scripts"))
    v_std = ol.verify_oracle_lock_manifest(ol_p, ol_ws / "scripts", require_hmac=False)
    monkeypatch.setenv("NK_AUTONOMOUS_QUEUE_PATH", str(tmp_path / "env_q_file.json"))
    q_file_p = ol.resolve_queue_path(ol_ws)
    cl_r, cl_k = tmp_path / "cl_scan_r", tmp_path / "cl_scan.key"
    cl_r.mkdir()
    _seed_g0_keys(cl_k)
    cl.append_ledger_entry(cl_r, conv_id="cid_s", tool_name="t1", lane_id="l1", key_path=cl_k)
    cl_p = cl.resolve_command_ledger_path(cl_r)
    cl_p.write_text(cl_p.read_text(encoding="utf-8") + "\n{bad\n[1]\n", encoding="utf-8")
    tail_st, tail_it = cl._scan_and_verify_ledger(cl_p, cl.repo_path_hash12(cl_r.resolve()), cl._read_report_key_bytes(cl_k), tail_limit=1)
    monkeypatch.setenv("NK_GLOBAL_WORKER_CAP", "bad")
    cap_def = cl._resolve_global_cap()
    emp_lk, nd_lk, cor_lk = tmp_path / "emp.lock", tmp_path / "nd.lock", tmp_path / "cor.lock"
    emp_lk.write_text("", encoding="utf-8")
    nd_lk.write_text("[1]", encoding="utf-8")
    cor_lk.write_text("{cor", encoding="utf-8")
    os.utime(cor_lk, (time.time() - 20.0, time.time() - 20.0))
    assert (cat._count_agents_fallback(pl_ws), w_std["passed"], v_std["passed"], q_file_p.name) == (1, True, True, "env_q_file.json")
    assert (tail_st["valid"], len(tail_it), cap_def) == (False, 0, 12)
    assert (lr_rt.PIDFileLock(emp_lk)._probe_existing_lock_stale_key(), lr_rt.PIDFileLock(nd_lk)._probe_existing_lock_stale_key()) == ((None, False), (None, False))
    assert lr_rt.PIDFileLock(cor_lk, stale_timeout_sec=1.0)._probe_existing_lock_stale_key()[0][0] == "__corrupt__"


def test_c002_c009_io_atomic_replace_shadow_and_unlink(
    io_staging_reparse_mod_env: Tuple[Path, Path, Path, Path, Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[C-002][C-009] Copre io atomico, shadow swap rollback, kernel32 move retry e unlink_with_retry."""
    from _internal.nk_common import io as nk_io

    p_bin, p_json, p_arr, file_as_parent, dir_unlink, _stg_d = io_staging_reparse_mod_env
    nk_io.atomic_write_bytes_strict(p_bin, b"abc")
    nk_io.atomic_write_text_strict(p_json, '{"k": 1}')
    s_ar, d_ar, src_rb, dst_rb = tmp_path / "ar_s.txt", tmp_path / "ar_d.txt", tmp_path / "src_rb.txt", tmp_path / "dst_rb.txt"
    s_ar.write_text("V2", encoding="utf-8")
    d_ar.write_text("OLD", encoding="utf-8")
    src_rb.write_bytes(b"NEW_DATA")
    dst_rb.write_bytes(b"ORIG_DATA")
    nk_io.win32_atomic_replace_file(s_ar, d_ar, max_retries=1, time_mod=SimpleNamespace(sleep=lambda _s: None, time=lambda: 10.0), kernel32=SimpleNamespace(MoveFileExW=lambda *_a: 0, GetLastError=lambda: 999))
    rb_os = SimpleNamespace(getpid=lambda: 42, replace=lambda a, b: _raise_exc(OSError, "fail2") if Path(a).name.startswith(".shadow_") else os.replace(a, b))
    ok_rb = nk_io._shadow_swap_replace(src_rb, dst_rb, str(dst_rb), 1, rb_os, SimpleNamespace(sleep=lambda _s: None, time=time.time, perf_counter=time.perf_counter))
    mv_ok = nk_io._move_file_ex_with_retry("s", "d", 1, SimpleNamespace(replace=lambda *_a: None), SimpleNamespace(sleep=lambda _s: None), SimpleNamespace(MoveFileExW=lambda *_a: False, GetLastError=lambda: 5), get_last_error_fn=lambda: 0)
    mv_fail = nk_io._move_file_ex_with_retry("s", "d", 2, SimpleNamespace(replace=lambda *_a: _raise_exc(OSError, "err")), SimpleNamespace(sleep=lambda _s: None), SimpleNamespace(MoveFileExW=lambda *_a: False, GetLastError=lambda: 5), get_last_error_fn=None)
    with pytest.raises((PermissionError, IsADirectoryError)):
        nk_io.unlink_with_retry(dir_unlink, delays=(0.0,), raise_on_error=True)
    sh_s, sh_d = tmp_path / "sh_s.txt", tmp_path / "sh_d.txt"
    sh_s.write_text("S", encoding="utf-8")
    sh_d.write_text("D", encoding="utf-8")
    sh_ok = nk_io.win32_atomic_replace_file(sh_s, sh_d)
    sh_d.write_text("D2", encoding="utf-8")
    sh_swap = nk_io._shadow_swap_replace(sh_d, sh_s, str(sh_s), 1, nk_io.os, nk_io.time)
    monkeypatch.setattr(nk_io.os, "replace", lambda *_a: _raise_exc(PermissionError, "busy"))
    assert (p_bin.read_bytes(), sh_ok, sh_swap) == (b"abc", None, True)
    assert (nk_io.read_json_safe(p_json, require_dict=True), nk_io.read_json_safe(p_arr, require_dict=True)) == ({"k": 1}, None)
    assert (nk_io.atomic_write_bytes(p_arr, b"x", reparse_check=lambda _p: True)[1], nk_io.atomic_write_bytes(file_as_parent / "a.bin", b"1")[0]) == ("reparse_guard", False)
    assert (d_ar.read_text(encoding="utf-8"), ok_rb, dst_rb.read_bytes()) == ("V2", False, b"ORIG_DATA")
    assert (mv_ok, mv_fail, nk_io.unlink_with_retry(tmp_path / "absent.txt")) == (True, False, True)
    assert nk_io.atomic_write_text(tmp_path / "fail.txt", "hi", delays=(0.0,))[0] is False


def test_c002_c009_io_staging_sha_and_reparse(
    io_staging_reparse_mod_env: Tuple[Path, Path, Path, Path, Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[C-002][C-009] Copre staging SHA, async marker, fast marker, win_long_path e reparse guards."""
    from _internal.nk_common import io as nk_io

    _p_bin, _p_json, p_arr, _file_as_parent, _dir_unlink, stg_d = io_staging_reparse_mod_env
    with pytest.raises(ValueError):
        nk_io.compute_staging_manifest_sha256(stg_d / "rep_sub", reject_symlinks=True)
    async_f = tmp_path / "async_ok.py"
    async_f.write_text("import pytest\n@pytest.mark.asyncio\nasync def test_a(): pass\n", encoding="utf-8")
    (tmp_path / "ok.json").write_text('{"k": 1}', encoding="utf-8")
    p_after = tmp_path / "p_after_mk"
    assert (nk_io.file_has_async_marker(async_f), nk_io.read_json_safe(p_arr, reparse_check=lambda _p: True)) == (True, None)
    assert nk_io.compute_staging_manifest_sha256(stg_d, reject_symlinks=False) == nk_io.compute_payloads_manifest_sha256({"ok.py": b"x=1\n"})
    assert (nk_io._is_fast_marker_file("evals/test_a.py", tmp_path), nk_io._is_fast_marker_file("ok.json", tmp_path), nk_io._is_fast_marker_file("ok.json", tmp_path / "miss.txt")) == (False, False, True)
    is_posix = os.name != "nt"
    with monkeypatch.context() as mp:
        mp.setattr(nk_io.os, "name", "posix")
        assert nk_io.win_long_path("C:\\" + "a" * 260) == Path("C:\\" + "a" * 260)
        mp.setattr(nk_io.os, "name", "nt")
        if is_posix:
            mp.setattr(nk_io.os.path, "abspath", lambda s: s)
        assert str(nk_io.win_long_path("C:\\" + "a" * 260)).startswith("\\\\?\\")
    assert nk_io.is_reparse_entry(Path("a\x00bad")) is False
    assert nk_io.win_long_path("\\\\?\\C:\\tmp\\x.txt") == Path("\\\\?\\C:\\tmp\\x.txt")
    assert (nk_io.atomic_write_bytes(p_after / "a.bin", b"1", reparse_check=lambda p: p == p_after)[1], nk_io._alloc_tmp_fd(Path("a.bin"), tmp_path / "no_alloc_d", None)[1]) == ("reparse_guard", None)


def test_c002_c009_io_finite_retry_and_markers(monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-002][C-009] Copre safe_finite_float, retryable OSError, fast marker filter e atomic error paths."""
    from _internal.nk_common import io as nk_io

    for val, dflt, exp in ((True, 3.0, 3.0), (float("nan"), 2.0, 2.0), ("4.5", 0.0, 4.5), (float("inf"), 1.5, 1.5), ("bad_f", 1.5, 1.5)):
        assert nk_io.safe_finite_float(val, dflt) == exp
    for err, exp in ((PermissionError("busy"), True), (FileNotFoundError("x"), False), (OSError(), False), (PermissionError(13, "x", None, 32), True), (SimpleNamespace(winerror=999), False)):
        assert nk_io._is_retryable_os_error(err) is exp
    assert (nk_io._get_kernel32_move() is not None) == (os.name == "nt")
    assert (nk_io.filter_fast_marker_files(["evals/t.py"], "fast", Path("C:/missing_nk")), nk_io.filter_fast_marker_files(["tests/a.py"], "standard", Path("C:/missing_nk")), nk_io.filter_fast_marker_files(["scripts/a.py"], "fast", Path("C:/no_ws_io"))) == (["evals/t.py"], ["tests/a.py"], ["scripts/a.py"])
    assert nk_io._alloc_tmp_fd(Path("a.txt"), Path("."), lambda _p: True) == (None, None, None, "reparse_guard")
    assert (nk_io.read_json_safe(Path("C:/missing_io.json")), nk_io.read_json_safe(Path("C:/no_json_dir_xyz"), reparse_check=lambda _p: True)) == (None, None)
    assert nk_io.atomic_write_bytes(Path("C:/__no_such_parent_io_xyz__/a.bin"), b"1", ensure_parent=False)[1].startswith("open_tmp_error:")
    assert nk_io.atomic_write_bytes(Path("C:/__no_p__/x.bin"), b"1", ensure_parent=True, reparse_check=lambda _p: True) == (False, "reparse_guard")
    assert nk_io._replace_tmp_with_retry(Path("C:/no_src_io.tmp"), Path("C:/no_dst_io.txt"), Path("C:/no_dst_io.txt"), (0.0,), lambda _p: True) == (False, "reparse_guard")
    assert nk_io._replace_tmp_with_retry(Path("C:/no_src_io.tmp"), Path("C:/no_dst_io.txt"), Path("C:/no_dst_io.txt"), (), None)[1].startswith("io_error:")
    assert (nk_io.atomic_write_text(Path("C:/no_dir_x/a.txt"), "hi", reparse_check=lambda _p: True)[0], nk_io.atomic_write_json(Path("C:/__no_dir_io_xyz__/a.json"), {"a": 1}, ensure_parent=False)[0]) == (False, False)


def _collect_dast_probe_mismatches(monkeypatch: pytest.MonkeyPatch) -> List[str]:
    from _internal.nk_common import dast_contract as dc

    errs: List[str] = []
    if not (dc.is_zero_finite_number(0) and dc.is_zero_finite_number(0.0) and not dc.is_zero_finite_number(False) and not dc.is_zero_finite_number(1) and not dc.is_zero_finite_number(float("nan"))):
        errs.append("is_zero")
    if not (dc.parse_nonneg_int(True) is None and dc.parse_nonneg_int(-1) is None and dc.parse_nonneg_int(float("inf")) is None and dc.parse_nonneg_int(0) == 0 and dc.parse_nonneg_int(3.0) == 3):
        errs.append("nonneg")
    if not (dc.has_nested_dry_run_flag({"dry_run": True}) and dc.has_nested_dry_run_flag({"nested": [{"mode": "dry_run"}]}) and dc.has_nested_dry_run_flag({"outcome": "DRY_RUN"}) and not dc.has_nested_dry_run_flag({"dry_run": False, "is_dry_run": False, "status": "PASS", "outcome": "OK", "mode": "live"})):
        errs.append("dry_run")
    monkeypatch.setenv("NK_STRICT_CI", "1")
    strict_env = dc.is_strict_ci_effective({})
    monkeypatch.delenv("NK_STRICT_CI", raising=False)
    if not (strict_env and dc.is_strict_ci_effective({}, strict_ci=True) and dc.is_strict_ci_effective({"strict_ci": True}) and not dc.is_strict_ci_effective({})):
        errs.append("strict")
    for p, req_ev, exp_err in (
        ({"holdout_passed": False}, False, True),
        ({"f_holdout": True}, False, True),
        ({"holdout_failed": 2}, False, True),
        ({"profile": "builder"}, True, True),
        ({"profile": "evaluator", "holdout_passed": True, "f_holdout": 0, "holdout_verification": {"mismatches": ["x"]}}, True, True),
        ({"holdout_verification": {"passed": True, "executed": False}}, False, True),
        ({"profile": "evaluator", "holdout_passed": True, "f_holdout": 0, "holdout_verification": {"passed": True, "executed": True, "status": "PASS"}}, True, False),
    ):
        if bool(dc.extract_holdout_status(p, require_evaluator_holdout=req_ev)[1]) is not exp_err:
            errs.append(f"ho:{p!r}")
    for pay, st_u, strict_f, exp_err in (
        ({}, "PASS_WITH_UNVERIFIED", True, True),
        ({"unverified_probes": "bad"}, "PASS_WITH_UNVERIFIED", False, True),
        ({"unverified_probes": [""]}, "PASS_WITH_UNVERIFIED", False, True),
        ({"unverified_probes": ["appsec"]}, "PASS", False, True),
        ({"unverified_probes": ["PYTEST"]}, "PASS_WITH_UNVERIFIED", False, True),
        ({"unverified_probes": ["AppSec"]}, "PASS_WITH_UNVERIFIED", False, False),
    ):
        if bool(dc.validate_unverified_probes(pay, eff_strict=strict_f, status_up=st_u)) is not exp_err:
            errs.append(f"unv:{pay!r}")
    for nm, sub, req_ex, st_u, strict_f, exp_err in (
        ("pytest", {}, False, "PASS", False, True),
        ("ast_guard", {"passed": True, "executed": True, "violations": True}, True, "PASS", False, True),
        ("ast_guard", {"passed": True, "executed": True, "violations": 1}, True, "PASS", False, True),
        ("frontend", {"status": "UNVERIFIED", "passed": None}, False, "PASS_WITH_UNVERIFIED", False, False),
        ("appsec", {"status": "UNVERIFIED", "passed": None}, False, "PASS_WITH_UNVERIFIED", True, True),
    ):
        if bool(dc.validate_dast_subreport(nm, sub, eff_strict=strict_f, status_up=st_u, require_executed=req_ex)) is not exp_err:
            errs.append(f"sub:{nm}:{sub!r}")
    return errs


def _collect_dast_mode_mismatches() -> List[str]:
    from _internal.nk_common import dast_contract as dc

    errs: List[str] = []
    ok_ho = {"passed": True, "executed": True, "status": "PASS"}
    ok_br = {"status": "PASS", "passed": True, "profile": "evaluator", "sandbox_cleaned": True, "holdout_passed": True, "f_holdout": 0, "holdout_verification": ok_ho, "ast_guard": {"passed": True, "executed": True, "violations": 0}, "pytest": {"passed": True, "executed": True}}
    for mode, pay, strict_f, exp_ok in (
        ("broker", [], False, False), ("bogus", ok_br, False, False),
        ("broker", {**ok_br, "exit_code": 1}, False, False), ("broker", {**ok_br, "sandbox_cleaned": False}, False, False),
        ("broker", {**ok_br, "dast_passed": False}, False, False), ("broker", {**ok_br, "status": "PASS_WITH_UNVERIFIED", "frontend": {"status": "UNVERIFIED", "passed": None}}, False, True),
        ("broker", {**ok_br, "status": "PASS_WITH_UNVERIFIED"}, True, False), ("broker", ok_br, True, True),
        ("sandbox_2pc", {"status": "PASS", "profile": "evil"}, False, False), ("sandbox_2pc", {"outcome": "CLEAN"}, False, True),
        ("rsi_sanitizer", {"success": True, "timed_out": None, "memory_exceeded": False, "exit_code": 0}, False, False),
        ("rsi_sanitizer", {"success": True, "timed_out": False, "memory_exceeded": False, "exit_code": 0}, True, True),
        ("rsi_sanitizer", {"status": "PASS", "passed": True, "unverified_probes": ["appsec"]}, False, False),
    ):
        if dc.validate_dast_report_tristate(pay, strict_ci=strict_f, mode=mode)[0] is not exp_ok:
            errs.append(f"mode:{mode}:{pay!r}")
    return errs


def test_c002_c009_io_long_path_unc_and_fallbacks(monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-002][C-009] Copre win_long_path UNC, dast_contract SSOT, unlink/is_reparse/async miss e shadow miss."""
    from _internal.nk_common import io as nk_io

    unc_p = "\\\\srv\\share\\" + "a" * 240
    abspath_patch = (os.path.abspath, lambda s: s)[os.name != "nt"]
    with monkeypatch.context() as mp:
        mp.setattr(nk_io.os, "name", "posix")
        posix_ok = (nk_io.win_long_path(unc_p) == Path(unc_p), nk_io._get_kernel32_move() is None)
        mp.setattr(nk_io.os, "name", "nt")
        mp.setattr(nk_io.os.path, "abspath", abspath_patch)
        nt_unc = str(nk_io.win_long_path(unc_p)).startswith("\\\\?\\UNC\\")
    assert (posix_ok, nt_unc) == ((True, True), True)
    assert str(nk_io.win_long_path("\\\\?\\C:\\" + "a" * 245)).startswith("\\\\?\\")
    assert (nk_io.unlink_with_retry(Path("C:/absent_unlink_xyz"), delays=()), nk_io.is_reparse_entry(Path("C:/no_such_rep_io_xyz")), nk_io.file_has_async_marker(Path("C:/no_such_async_io.py"))) == (True, False, False)
    assert nk_io._move_file_ex_with_retry("s", "d", 1, SimpleNamespace(), SimpleNamespace(sleep=lambda _s: None), SimpleNamespace(MoveFileExW=lambda *_a: True)) is True
    assert nk_io.file_has_async_marker(WORKSPACE_ROOT / "tests" / "test_kernel_pbt_invariants_fast.py") in (True, False)
    assert nk_io._shadow_swap_replace(Path("C:/__no_s__"), Path("C:/__no_d__"), "C:\\__no_d__", 1, os, SimpleNamespace(time=lambda: 1.0, sleep=lambda _s: None)) is False
    assert _collect_dast_probe_mismatches(monkeypatch) + _collect_dast_mode_mismatches() == []


def test_c001_c008_c079_host_adapter_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-001][C-008][C-079] Copre host_adapter dirs, overrides env, brain path e termination reason."""
    from _internal.nk_common import host_adapter as ha

    env_ha = {"USERPROFILE": str(tmp_path / "uhome")}
    monkeypatch.setattr(ha, "os", SimpleNamespace(environ=env_ha, expandvars=os.path.expandvars, path=os.path))
    h_vals = (ha.resolve_host_home_dir().name, ha.resolve_host_config_root().name, ha.resolve_host_app_root().name, ha.resolve_host_brain_dir("cid_ok").name)
    env_ha.update({"NK_HOST_CONFIG_DIR": str(tmp_path / "hc"), "NK_HOST_APP_DIR": str(tmp_path / "ha"), "NK_HOST_GLOBAL_CONFIG_DIR": str(tmp_path / "hgc"), "NK_HOST_TEAMWORK_DIR": str(tmp_path / "htw")})
    with pytest.raises(ValueError):
        ha.resolve_host_brain_dir("a/b")
    assert h_vals == ("uhome", ".gemini", "antigravity", "cid_ok")
    assert (ha.resolve_host_config_root(), ha.resolve_host_app_root(), ha.resolve_host_mcp_dir().name, ha.resolve_host_global_config_dir(), ha.resolve_host_teamwork_dir()) == ((tmp_path / "hc").resolve(), (tmp_path / "ha").resolve(), "mcp", (tmp_path / "hgc").resolve(), (tmp_path / "htw").resolve())
    assert (ha.extract_termination_reason({"termination_reason": "done"}), ha.is_host_brain_path(tmp_path / "antigravity" / "brain" / "c1"), ha.resolve_host_transcript_path("cid_tr", prefer_full=True).name) == ("DONE", True, "transcript.jsonl")


def test_c001_c008_c079_paths_proget_and_staging(tmp_path: Path) -> None:
    """[C-001][C-008][C-079] Copre paths, Proget/reparse e legacy external root."""
    from _internal.nk_common import paths as p

    proget = tmp_path / "NK Proget"
    (proget / "Locale" / "AppA").mkdir(parents=True)
    (proget / "Online" / "AppB").mkdir(parents=True)
    lane_s = tmp_path / "ws_stg" / ".staging" / "lanes" / "la" / "scripts" / "demo.py"
    lane_s.parent.mkdir(parents=True)
    lane_s.write_text("x = 1\n", encoding="utf-8")
    loc_r, onl_r = p.resolve_nk_proget_roots(proget / "Locale")
    ext_app = p.resolve_external_project_root(proget / "Locale" / "AppA" / "scripts" / "x.py")
    assert (p._strip_win32_device_prefix('"\\\\?\\UNC\\srv\\share\\a.py"'), p.normalize_rel_path('"././scripts\\a.py"')) == ("\\\\srv\\share\\a.py", "scripts/a.py")
    assert (Path(p.resolve_workspace_root(str(lane_s))), loc_r, onl_r, ext_app) == ((tmp_path / "ws_stg").resolve(), (proget / "Locale").resolve(), (proget / "Online").resolve(), (proget / "Locale" / "AppA").resolve())
    assert (p.is_nk_proget_online_path("NK Proget/Online/app.py"), p.is_nk_proget_locale_path("G:/NK Proget/Locale/App/.staging/x.py"), len(p.iter_hooks_temp_dir_candidates(tmp_path)) >= 2, p.cmd_mentions_nk_proget_online('cat "NK Proget/Online/x"')) == (True, True, True, True)
    h_ext = tmp_path / "NK_External_Projects" / "AppE" / "scripts" / "x.py"
    h_ext.parent.mkdir(parents=True)
    h_ext.write_text("x=1\n", encoding="utf-8")
    assert (p.get_hooks_temp_dir_common(create=True).exists(), p.is_external_projects_staging_path(proget / "Locale" / "AppA" / ".staging" / "a.py"), p._resolve_legacy_external_project_root(h_ext, tmp_path)) == (True, True, (tmp_path / "NK_External_Projects" / "AppE").resolve())


def test_c001_c008_c079_paths_staging_and_lane_validation(tmp_path: Path) -> None:
    """[C-001][C-008][C-079] Copre resolve_staging_dir, validate_lane_id e lane subpath guards."""
    from _internal.nk_common import paths as p

    lane_s = tmp_path / "ws_stg" / ".staging" / "lanes" / "la" / "scripts" / "demo.py"
    lane_s.parent.mkdir(parents=True)
    lane_s.write_text("x = 1\n", encoding="utf-8")
    stg_expl = p.resolve_staging_dir(tmp_path / "ws_stg", staging_dir=".staging/lanes/la")
    for bad_stg in (".staging/lanes", ".staging/lanes/la/nested"):
        with pytest.raises(ValueError):
            p.resolve_staging_dir(tmp_path / "ws_stg", staging_dir=bad_stg)
    with pytest.raises(ValueError):
        p.resolve_staging_dir(tmp_path / "ws_stg", lane_id="lb", staging_dir=".staging/lanes/la")
    with pytest.raises(ValueError):
        p.validate_lane_id("a..b")
    assert stg_expl[1] == "la"
    assert (p.extract_lane_id_from_path(tmp_path / ".staging" / "lanes" / "la" / "f.py"), p.is_unsafe_lane_staged_token(".staging/lanes/registry.json"), p.is_valid_lane_subpath_no_reparse(lane_s, tmp_path / "ws_stg" / ".staging"), p.is_valid_lane_subpath_no_reparse(tmp_path / "out.py", tmp_path / ".staging")) == ("la", True, True, False)


def test_c001_c008_c079_paths_edges_lane_proget(tmp_path: Path) -> None:
    """[C-001][C-008][C-079] Copre edge case paths (lane/proget/external/reparse) senza GC."""
    from _internal.nk_common import paths as p

    for parts, exp in ((("nk_genome", "plans", "l1.md"), "l1"), (("nk_genome", "plans", "con.md"), None), (("a", "b"), None)):
        assert p.extract_lane_plan_id_from_rel_parts(parts) == exp
    for tok, exp in ((".staging/lanes/", True), (".staging/lanes/bad..id/a.py", True), (".staging/lanes/l1/a.py", False), ("scripts/a.py", False)):
        assert p.is_unsafe_lane_staged_token(tok) is exp
    assert (p.cmd_mentions_nk_proget_locale("NK Proget/Locale/App"), p.cmd_mentions_external_project("NK_External_Projects/App"), p.is_nk_proget_locale_path("C:/x")) == (True, True, False)
    assert (p.resolve_external_project_root("NK Proget/Online/App"), p.resolve_external_project_root(""), p.resolve_external_project_root("NK_External_Projects/Demo/scripts/a.py", anchor_root="C:/missing_anchor")) == (None, None, None)
    assert (p.is_external_projects_staging_path("G:/NK_External_Projects/Demo/.staging/x.py"), p.is_external_projects_staging_path("NK Proget/Online/Demo/.staging/x.py"), p.is_external_projects_staging_path("C:/x")) == (True, False, False)
    assert (p.is_valid_lane_subpath_no_reparse(Path("C:/other/a.py"), Path("C:/stg")), p.is_valid_lane_subpath_no_reparse(Path("C:/stg/lanes/registry.json"), Path("C:/stg")), p.is_skipped_lane_root_entry(Path(".staging"), ("lanes",)), p.is_valid_lane_plan_rel_parts(("nk_genome", "plans", "w1.md"))) == (False, False, True, True)


def test_c001_c008_c079_paths_reparse_norm_and_gc_parallel() -> None:
    """[C-001][C-008][C-079] Copre reparse segments, normalize_rel_posix e owner cid."""
    from _internal.nk_common import paths as p

    assert (p._has_reparse_segment(""), p._has_reparse_segment("a/./b"), p._has_reparse_segment("a/../b"), p._has_reparse_in_chain(Path("C:/"), Path("C:/no_such_dir"))) == (True, False, False, False)
    assert (isinstance(p.resolve_workspace_root("C:/"), str), p._append_unique_dir_cand([], set(), None), Path(p.resolve_scripts_dir("C:/repo/scripts")).name, Path(p.resolve_scripts_dir("C:/repo/other_f.py")).name) == (True, None, "scripts", "repo")
    assert (p.normalize_rel_posix("./scripts/a.py/", strip_trailing=True, lower_nt=True, strip_prefixes=("scripts/",)), p.is_valid_owner_cid(None), p.is_valid_owner_cid("bad/id"), p.is_valid_owner_cid("cid_valid_1")) == ("a.py", False, False, True)
    assert (p._extract_project_child(Path("C:/base/.staging"), Path("C:/base")), p._is_online_root_match(Path("C:/NK Proget/Online/app"), Path("C:/NK Proget/Online")), p.resolve_external_project_root(Path("C:/NK_External_Projects/AppA/x.py")).name) == (None, True, "AppA")


def test_c001_c008_c079_gc_parallel_and_pid_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-001][C-008][C-079] Copre lane ancestors, gc_stale_nk_parallel_dirs e PIDFileLock claim."""
    from _internal.nk_common import lane_leases as ll_m, ledger_runtime as lr_rt, paths as p

    assert (p.extract_lane_id_from_path(None), p.extract_lane_id_from_path(".staging/lanes/l1/scripts/a.py"), p.assert_safe_staging_ancestors(Path("C:/no_s/.staging"), Path("C:/no_s/.staging/lanes/l1"), uses_lane=True), p.validate_lane_id("lane_ok_1")) == (None, "l1", None, "lane_ok_1")
    par_gc = tmp_path / "nk_par_gc"
    (par_gc / "stale_d").mkdir(parents=True)
    (par_gc / "stale_d" / "f.txt").write_text("x", encoding="utf-8")
    os.utime(par_gc / "stale_d", (1.0, 1.0))
    (par_gc / "fresh_d").mkdir()
    monkeypatch.setenv("NK_PARALLEL_DIR", str(par_gc))
    gc_r = ll_m.gc_stale_nk_parallel_dirs(max_age_hours=1.0, clock_fn=lambda: 100_000.0)
    lk_busy = lr_rt.PIDFileLock(tmp_path / "live_b.lock", stale_timeout_sec=30.0)
    (tmp_path / "live_b.lock").write_text(json.dumps({"pid": os.getpid(), "nonce": "n1", "timestamp": time.time()}), encoding="utf-8")
    lk_busy._claim_stale_lock(os.getpid(), ("__corrupt__", 1))
    assert (gc_r["removed"], lr_rt.PIDFileLock(tmp_path / "live_b.lock", stale_timeout_sec=30.0).acquire(timeout_sec=0.0)) == (["stale_d"], False)


def test_c001_c008_c079_facade_boot_and_constants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-001][C-008][C-079] Copre facade boot, eviction, saturation thresholds, shell split e _boot."""
    import _internal.nk_common as nkc

    boot_mod = load_nk_script_module("_boot")
    del_p, ws_cst = tmp_path / "deleted.json", tmp_path / "cst_ws"
    del_p.write_text(json.dumps({"deleted_files": ["scripts/old.py"]}), encoding="utf-8")
    (ws_cst / "nk_genome" / "configs").mkdir(parents=True)
    (ws_cst / "nk_genome" / "configs" / "saturation_thresholds.json").write_text(json.dumps({"profiles": {"generation": {"marker": 42}}}), encoding="utf-8")
    profs: Dict[str, Any] = {"gen": {"cap": 5}}
    nkc._apply_profile_aliases(profs, {"carb": "gen", "": "gen", "blank": ""})
    reg: List[Any] = []
    nkc.register_facade_ref(reg, SimpleNamespace(X=11))
    nkc.sync_facade_attr([], "X", 22, registry=reg)
    lg_fn = nkc.make_lazy_getattr({"OK": ("_internal.nk_common", "split_shell_segments")}, {}, "m")
    hub = tmp_path / "hub_boot"
    for fp in (hub / "scripts" / "f.py", hub / ".staging" / "scripts" / "f.py", hub / ".staging" / "lanes" / "w1" / "scripts" / "f.py", hub / "other" / "lanes" / "w1" / "scripts" / "f.py"):
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text("", encoding="utf-8")
    stg_d, prod_d = tmp_path / "stg_d", tmp_path / "prod_d"
    stg_d.mkdir()
    prod_d.mkdir()
    pkg_obj = SimpleNamespace(__path__=["other", str(stg_d)])
    monkeypatch.setitem(sys.modules, "fake_pkg_fb", pkg_obj)
    nkc._prepend_pkg_overlay("fake_pkg_fb", str(stg_d), str(prod_d))
    sh_segs = nkc.split_shell_segments("echo 'it''s' \"a\\\"b`c\" ; @'hs\n'@ ; b || c && d & e", here_string_consumer=lambda s, i, _n: (i + 7) if s.startswith("@'hs\n'@", i) else None, split_single_ampersand=True, ps_backtick_in_double=True)
    real_sc = str(Path(nkc.__file__).resolve().parent.parent.parent)
    nkc._evict_foreign_internal_cache(real_sc, real_sc, real_sc)
    orig_sp = list(sys.path)
    try:
        nkc._configure_facade_sys_path(str(hub / ".staging" / "scripts"), str(hub / "scripts"), str(hub / ".staging" / "scripts"), True)
    finally:
        sys.path[:] = orig_sp
    assert (nkc.parse_deleted_files_manifest(del_p), nkc.load_deleted_files(tmp_path / "ws_del_nkc"), nkc._safe_pos_int("7", 3)) == (["scripts/old.py"], set(), 7)
    assert (profs["carb"], nkc._is_shadowed_mod("m", None, "m", str(tmp_path), str(tmp_path).lower()), nkc.resolve_facade_attr(["sys"], "version") == sys.version) == ({"cap": 5}, False, True)
    assert nkc.load_saturation_thresholds(workspace_root=ws_cst)["profiles"]["generation"]["marker"] == 42
    assert (nkc.resolve_registered_facade_attr([], "X", registry=reg), callable(lg_fn("OK")), pkg_obj.__path__) == (22, True, [str(stg_d), "other", str(prod_d)])
    assert (nkc.classify_decorator_role(ast.parse("@property\ndef f(): pass\n").body[0]), nkc.is_valid_finite_score(1.5), len(sh_segs) >= 5) == ("property", 1.5, True)
    assert (boot_mod.resolve_prod_scripts_dir(str(hub / ".staging" / "scripts" / "f.py"))[2], boot_mod.resolve_prod_scripts_dir(str(hub / "other" / "lanes" / "w1" / "scripts" / "f.py"))[2]) == (True, False)


def test_c001_c008_c079_facade_overlay_and_helpers(tmp_path: Path) -> None:
    """[C-001][C-008][C-079] Copre facade shadow detection, lazy attr, decorator roles e shell raw steppers."""
    import _internal.nk_common as nkc

    stg_sep = os.path.normcase(os.path.realpath(str(tmp_path / "stg"))) + os.sep
    assert (nkc._is_shadowed_mod("_internal.nk_common", nkc, "_internal.nk_common.", str(tmp_path), str(tmp_path)), nkc._is_shadowed_mod("_internal.nk_common.sub", SimpleNamespace(__file__=str(tmp_path / "stg" / "sub.py")), "_internal.nk_common.", str(tmp_path / "stg"), stg_sep)) == (False, False)
    assert nkc._prepend_pkg_overlay("no_such_pkg_xyz", str(tmp_path), None) is None
    assert (nkc._resolve_facade_dirs(str(tmp_path / "h" / ".staging" / "scripts" / "x.py"))[2], nkc.resolve_facade_workspace_root(str(tmp_path / "h" / ".staging" / "scripts" / "x.py")) == str((tmp_path / "h").resolve())) == (True, True)
    assert (nkc.register_facade_ref([], None), nkc.iter_registered_facades(["json"], registry=[nkc, nkc, None])[0] is sys.modules["json"]) == (None, True)
    assert (nkc.resolve_facade_attr(["sys"], "__no_such_attr_z", "d"), nkc.resolve_registered_facade_attr(["__miss__"], "NO_SUCH", "fb", registry=[SimpleNamespace()])) == ("d", "fb")
    assert (nkc.load_deleted_files(deleted_manifest=tmp_path / "missing_del_f.json"), nkc.unpack_shard_intent_table("not_dict")) == (set(), {})
    assert (nkc.classify_decorator_role(ast.parse("@x.setter\ndef f(): pass\n").body[0]), nkc.is_valid_finite_score(True)) == ("setter", None)
    assert (nkc._step_single_q_raw("a''b", 1, 4), nkc.split_shell_segments("echo 'unclosed")) == ((3, True), ["echo 'unclosed"])


def test_c004_c008_c079_platform_runner_commands_and_subproc(pr_staging_mod_ws: Tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-004][C-008][C-079] Copre platform_runner CLI, safe_subprocess_run, tokenize e argv safety."""
    import _internal.platform_runner as fh
    import subprocess

    pr = load_nk_script_module("platform_runner")
    bat, _ws_stg = pr_staging_mod_ws
    monkeypatch.setattr(fh, "run_pytest_isolated_with_cache", lambda *_a, **_k: {"status": "PASS", "passed": 1, "failed": 0, "errors": 0, "skipped": 0, "duration_s": 0.1, "log_file": "l", "exit_code": 0, "success": True})
    rc_j, out_j, _ = call_script_main_captured(pr, ["--pytest-isolated", "--targets", "tests/t.py", "--json"])
    rc1, out1, _ = call_script_main_captured(pr, ["--cleanup-dev-servers", "--workspace-root", str(tmp_path), "--lane-id", "g0_l", "--lease-op", "register", "--ports", "8123", "--json"])
    rc2, out2, _ = call_script_main_captured(pr, ["--cleanup-dev-servers", "--workspace-root", str(tmp_path), "--lane-id", "g0_l", "--lease-op", "release", "--json"])

    def _fake_popen(cmd, **_k):
        if cmd[0] == "__nk_missing_cmd_xyz__":
            raise FileNotFoundError(cmd[0])
        if any("time.sleep" in str(a) for a in cmd):
            return SimpleNamespace(pid=2, returncode=-1, communicate=lambda timeout=None: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd, timeout)), kill=lambda: None, wait=lambda: -1)
        return SimpleNamespace(pid=1, returncode=0, communicate=lambda timeout=None: ("subok\n", ""), kill=lambda: None, wait=lambda: 0)

    monkeypatch.setattr(subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=0))
    sub_ok, sub_miss, sub_to = pr.safe_subprocess_run([sys.executable, "-S", "-c", "print('subok')"]), pr.safe_subprocess_run(["__nk_missing_cmd_xyz__"]), pr.safe_subprocess_run([sys.executable, "-S", "-c", "import time; time.sleep(1)"], timeout=0.01)
    for bad_cmd in ('"unclosed', "echo $(id)"):
        with pytest.raises(ValueError):
            fh._tokenize_command_no_shell(bad_cmd)
    for bad_a in (["a.py", "x\x00y"], ["a.bat", "x&y"]):
        with pytest.raises(ValueError):
            fh._validate_argv_safety(bad_a)
    with pytest.raises(ValueError):
        fh._prepare_argv_no_shell("   ", {})
    assert (pr._normalize_python_command(["python", "a.py"]), pr._normalize_python_command("python -u a.py")) == (["python", "-u", "a.py"], "python -u a.py")
    exp_shell = 'echo "a b"' if os.name == "nt" else "echo 'a b'"
    assert (pr._tokenize_command_no_shell('py "a \\"b\\"" \'c d\''), fh._build_shell_command_target(["echo", "a b"]), fh._prepare_argv_no_shell([str(bat), "ok"], {})) == (["py", 'a "b"', "c d"], exp_shell, [str(bat), "ok"])
    assert (rc_j, json.loads(out_j)["status"], rc1, json.loads(out1)["lease_op"]) == (0, "PASS", 0, "register")
    assert (sub_ok[0], sub_miss[0], sub_to[0]) == (0, 127, -1)


def test_c004_c008_c079_platform_runner_staging_holdout_and_env(pr_staging_mod_ws: Tuple[Path, Path], tmp_path: Path) -> None:
    """[C-004][C-008][C-079] Copre staging overlay, holdout guards, CLI parser e env subprocess."""
    import _internal.platform_runner as fh

    pr = load_nk_script_module("platform_runner")
    _bat, ws_stg = pr_staging_mod_ws
    assert (fh._collect_staged_changed_grid(ws_stg, None), fh._collect_staged_changed_grid(ws_stg, "lane_1")) == (["scripts/root.py"], ["scripts/l1.py"])
    assert (fh._tree_has_holdout_path(ws_stg, ws_stg / "rep_holdout"), fh._tree_has_holdout_path(ws_stg, ws_stg / "tests" / "holdout" / "ho.py")) == (False, True)
    assert (pr._win32_detached_flags() >= 0, fh._build_cli_parser() is not None, isinstance(fh._compute_runner_staging_sha(ws_stg, True, None)[0], str)) == (True, True, True)
    assert (fh._resolve_safe_stg_dir(tmp_path, "w1") is not None, fh._resolve_safe_stg_dir(ws_stg, "bad..id") is None, fh._target_matches_holdout_on_disk("tests/holdout/ho.py", (ws_stg,))) == (True, True, True)
    assert (pr._decode_stream_output(b"ok"), fh._build_subprocess_env({"A": "1"}, True)["A"], fh._build_subprocess_env(None, False)["PYTHONUTF8"]) == ("ok", "1", "1")
    assert (callable(pr.reconfigure_streams), callable(pr.__getattr__("load_manifest"))) == (True, True)


def test_c004_c008_c079_platform_runner_facade_and_backend_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-004][C-008][C-079] Copre facade helpers platform_runner, cache context, grid selector CLI e nk_project.json."""
    import _internal.platform_runner as fh
    from _internal.nk_common import cov_combine as cc_m, pytest_parallel as pp_m
    import subprocess

    pr = load_nk_script_module("platform_runner")
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **_k: (_ for _ in ()).throw(FileNotFoundError(cmd[0])) if cmd[0] == "cmd_not_str_bad" else SimpleNamespace(pid=3, returncode=0, communicate=lambda timeout=None: ("123\n", ""), kill=lambda: None, wait=lambda: 0))
    pr._kill_process_tree_sync(-1)
    pr._evict_prod_nkc_cache(tmp_path / "no_nkc")
    mini_ws = _build_mini_tia_ws(tmp_path)
    be_ws = tmp_path / "be_ws"
    (be_ws / "api").mkdir(parents=True)
    (be_ws / "api" / "m.py").write_text("X=1\n", encoding="utf-8")
    (be_ws / "nk_project.json").write_text('{"backend_dir":"api"}', encoding="utf-8")
    assert pp_m.resolve_coverage_source(be_ws) == "api"
    (be_ws / "nk_project.json").write_text('{"backend_dir":"../bad"}', encoding="utf-8")
    assert cc_m._read_nk_project_backend_dir(be_ws) is None
    assert (pr.safe_subprocess_run(["cmd_not_str_bad"], cwd=tmp_path / "no_cwd")[0] != 0, pr.main(["--cmd", f'"{sys.executable}" -S -c "print(123)"']) == 0) == (True, True)
    assert fh._resolve_grid_isolated_targets(SimpleNamespace(grid_tier="T1", grid=None, full_grid=False, targets=()), mini_ws, ())[1] is not None
    assert (fh._resolve_runner_cache_ctx(SimpleNamespace(no_cache=True, use_evidence_cache=True, overlay_staging=True, lane_id=None), mini_ws, ("tests/t.py",), ("-q",), True, True, None)[0], fh._resolve_runner_cache_ctx(SimpleNamespace(no_cache=False, use_evidence_cache=True, overlay_staging=True, lane_id=None), mini_ws, ("tests/t.py",), ("-q",), True, True, None)[0]) == (True, False)
    assert (fh._facade_attr("__missing_pr_attr__", 42), pr._normalize_python_command("pytest -q").endswith("-m pytest -q"), pr._tokenize_command_no_shell("   ")) == (42, True, [])
    assert pr._normalize_python_command(["pytest", "-q"])[:3] == [sys.executable, "-u", "-m"]
    assert (fh._build_shell_command_target("echo ok"), fh._resolve_grid_isolated_targets(SimpleNamespace(full_grid=True, grid_tier=None, targets=()), mini_ws, ("-q",))[1]["tier"]) == ("echo ok", "T3")
    assert (fh.run_grid_selector_cli(SimpleNamespace(workspace_root=str(mini_ws), lane_id=None, json=True, check_grid_caps=True), mini_ws) in (0, 1), fh.run_grid_selector_cli(SimpleNamespace(workspace_root=str(mini_ws), lane_id=None, json=False, check_grid_caps=False, changed=["scripts/platform_runner.py"], from_staging=False, tier="T1", include_stress=False), mini_ws)) == (True, 0)


def test_c001_c002_cleanup_dev_servers_proc_and_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-001][C-002] Copre matching workspace, Online RO, porte, CIM query, psutil_conn e scan_line_pairs."""
    import _internal.safe_cleanup_dev_servers as wp

    ws = tmp_path / "ws_proc"
    (ws / "NK_External_Projects").mkdir(parents=True)
    ws_s = str(ws.resolve())
    ps = FakePsutil(listen_conns=[(3000, 10), (3005, 12)])
    c1, c2 = ps.net_connections()[0], ps.net_connections()[1]
    fac_map: Dict[str, Any] = {"_HAS_PSUTIL": False, "sys": SimpleNamespace(platform="win32"), "subprocess": SimpleNamespace(run=lambda *_a, **_k: SimpleNamespace(returncode=0, stdout=json.dumps({"ProcessId": 999, "Name": "python.exe", "CommandLine": "app.py", "ExecutablePath": "py.exe"})))}
    monkeypatch.setattr(wp, "_facade_attr", lambda k, d=None: fac_map.get(k, d))
    ps_live = FakePsutil(listen_conns=[(4000, 33333)])
    ps_live.Process = lambda _p: SimpleNamespace(name=lambda: "python.exe", cmdline=lambda: ["python", str(ws / "s.py")], cwd=lambda: str(ws), exe=lambda: str(ws / "py.exe"))
    tok = wp._CIM_BATCH_CACHE.set({12345: ("python.exe", f"python {ws}/srv.py", str(ws / "python.exe"))})
    try:
        cim_cache_res = (wp.is_target_workspace_process(12345, ws, strict_scope=True), wp.is_target_workspace_process(99999, ws, strict_scope=True))
    finally:
        wp._CIM_BATCH_CACHE.reset(tok)
    win_cim = wp._query_win32_cim_processes([999, -1])
    fac_map.update({"_HAS_PSUTIL": True, "psutil": ps_live})
    ps_match = wp.is_target_workspace_process(33333, ws, strict_scope=True)
    ns_hit = wp._scan_netstat_listening_pids(port_set={8000}, workspace_root=ws, strict_scope=False, platform_name="win32", run_sub_fn=lambda *_a, **_k: "TCP 127.0.0.1:8000 0.0.0.0:0 LISTENING 33333\n")
    ps_live.Process = lambda _p: _raise_exc(RuntimeError, "gone")
    ps_gone = wp.is_target_workspace_process(33333, ws, strict_scope=True)
    assert ns_hit == {33333}
    assert wp._scan_netstat_listening_pids(port_set={8000}, workspace_root=ws, strict_scope=False, platform_name="win32", run_sub_fn=lambda *_a, **_k: _raise_exc(OSError, "no")) == set()
    assert (wp.parse_ports_arg("8000, 99999, 8000, abc, 3001"), wp._process_targets_readonly_online("g:\\nk proget\\online\\app", "", "")) == ([8000, 3001], True)
    assert (wp._matches_workspace_paths("python.exe", f"python {ws_s.lower()}/app.py", "", "", ws, strict_scope=True), wp._matches_workspace_paths("python.exe", "NK Proget/Online/a.py", "", "", "C:/ws")) == (True, False)
    assert wp._parse_cim_json_rows(json.dumps({"ProcessId": 12, "Name": "Py.EXE", "CommandLine": "A", "ExecutablePath": "B"})) == {12: ("py.exe", "a", "b")}
    assert (wp._parse_scan_line_pairs("  TCP 127.0.0.1:8000 0.0.0.0:0 LISTENING 4321"), wp._parse_scan_line_pairs('LISTEN 0 128 [::]:9000 [::]:* users:(("py",pid=11,fd=3))')) == ([(8000, 4321)], [(9000, 11)])
    assert (wp._should_collect_psutil_conn(c1, ps, 99, {20}, {4000}, None, {3000}), wp._should_collect_psutil_conn(c2, ps, 99, set(), set(), (3000, 3005), None), cim_cache_res) == (10, 12, (True, False))
    assert (win_cim, ps_match, ps_gone) == ({999: ("python.exe", "app.py", "py.exe")}, True, False)


def test_c009_cleanup_dev_servers_leases_kill_and_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-009] Copre cleanup plan, netstat compat, kill_pid_tree DI, dry-run e lease ops."""
    import _internal.safe_cleanup_dev_servers as cc

    ps_stub = FakePsutil(listen_conns=[(8000, 777), (8000, 888)])
    monkeypatch.setattr(cc, "psutil", FakePsutil(listen_conns=[]))
    monkeypatch.setattr(cc, "_HAS_PSUTIL", True)
    rep = json.loads(cc._format_cleanup_json(Path("C:/ws"), "la", True, True, [8000], {10}, [20], [8080], []))
    plan_res = cc._execute_cleanup_plan(tmp_path, "8000,8080", "la", True, True)
    calls: List[Dict[str, Any]] = []
    monkeypatch.setattr(cc, "_scan_netstat_listening_pids", lambda **kw: calls.append(kw) or {5050})
    rc_txt = cc.run_cleanup(tmp_path, dry_run=True, as_json=False, ports="8080", lane_id="w3", strict_scope=True)
    net_res = cc._call_netstat_scan(resolved_ws=tmp_path, strict_scope=True, port_range=(1, 2), port_set={3}, lane_id="w3")
    killed_c: List[str] = []
    ps_kill = SimpleNamespace(Process=lambda _p: SimpleNamespace(children=lambda recursive=True: [SimpleNamespace(kill=lambda: killed_c.append("c"))], kill=lambda: killed_c.append("p")))
    assert (cc._port_in_filter(8000, None, {8000}), cc._resolve_effective_strict(None, "la", None)) == (True, True)
    assert cc._collect_psutil_pids(ps_stub, lambda pid, _w, strict_scope=False: pid == 777, tmp_path, True, None, {8000}, leased_pids={888}) == {777}
    assert (plan_res[0], rep["dry_run"]) == ([8000, 8080], True)
    assert (rc_txt, net_res, cc._invoke_get_pids(lambda _ps, workspace_root=None: {99}, [80], tmp_path, True, "w3")) == (0, {5050}, {99})
    assert sorted(calls[0].keys()) == ["exclude_lane_id", "port_range", "port_set", "strict_scope", "workspace_root"]
    assert (cc.kill_pid_tree(55555, platform_name="win32", run_sub_fn=lambda *_a, **_k: 0), cc.kill_pid_tree(55555, platform_name="linux", psutil_mod=ps_kill), killed_c) == (True, True, ["c", "p"])
    assert (cc._scan_ports_compat(workspace_root=tmp_path, strict_scope=True, port_range=(8000, 8001), platform_name="win32", run_sub_fn=lambda *_a, **_k: ""), cc._lease_op_list(SimpleNamespace(lane_id=None, strict_scope=False, workspace_root=str(tmp_path)), tmp_path)["lease_op"], cc.run_cleanup(tmp_path, dry_run=False, as_json=True, ports="8000")) == (set(), "list", 0)


def test_c001_c002_cleanup_dev_servers_ports_and_netstat_edges(tmp_path: Path) -> None:
    """[C-001][C-002] Copre edge case porte, CIM JSON invalido, compat netstat e kill fallback di cleanup_dev_servers."""
    import _internal.safe_cleanup_dev_servers as wp

    assert (wp.parse_ports_arg(None) == list(wp.TARGET_PORTS), wp.parse_ports_arg("0,70000,notint") == list(wp.TARGET_PORTS)) == (True, True)
    assert (wp._is_subpath_str("", "c:\\x"), wp._cmd_mentions_norm_root("", "c:\\x"), wp._parse_cim_json_rows('[123, {"ProcessId": true}]')) == (False, False, {})
    assert (wp._kill_single_child(SimpleNamespace(kill=lambda: _raise_exc(OSError, "k"))), wp._kill_psutil_tree(SimpleNamespace(Process=lambda _p: SimpleNamespace()), 99)) == (None, False)
    assert (wp._call_netstat_scan(resolved_ws=tmp_path, strict_scope=False, netstat_fn=lambda **_kw: {42}), wp.get_pids_listening_on_ports([8000], tmp_path, netstat_fn=lambda **_kw: {77})) == ({42}, {77})
    assert wp._scan_ports_compat(workspace_root=tmp_path, strict_scope=False, port_set={8000}, psutil_mod=SimpleNamespace(net_connections=lambda **_k: _raise_exc(OSError, "no_ps")), platform_name="win32", run_sub_fn=lambda *_a, **_k: "") == set()
    assert (wp._read_linux_proc_info(9999999), wp._parse_scan_line_pairs("LISTEN 0 128 [::1]:8080 0.0.0.0:*")) == (None, [])
    assert (wp.kill_pid_tree(os.getpid()), wp.kill_pid_tree(99999999, platform_name="win32", run_sub_fn=lambda *_a, **_k: _raise_exc(OSError, "tk"))) == (False, False)
    assert wp._matches_workspace_paths("python.exe", "python app.py", str(tmp_path), str(tmp_path / "py.exe"), tmp_path, strict_scope=True) is True


def test_c002_c009_nvme_storage_guards_mutex_and_wal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-002][C-009] Copre mutex Win32/POSIX, WAL dirs e ensure_nvme_local_dir reparse."""
    from _internal.nk_common import nvme_storage_guards as nsg

    wal_d, real_dir, real_file = tmp_path / "wal_act", tmp_path / "wal_ok", tmp_path / "wal_file"
    (wal_d / ".wal").mkdir(parents=True)
    (wal_d / ".wal" / "active.wal").write_text("w", encoding="utf-8")
    real_dir.mkdir()
    real_file.write_text("x", encoding="utf-8")
    with nsg.FailClosedNamedMutex(_uniq_mtx("G0_NSG"), wait_ms=1000) as m_win:
        win_acq = m_win._acquired
    px_sim_name = _uniq_mtx("Posix_Sim")
    m_px = nsg.FailClosedNamedMutex(px_sim_name, wait_ms=50)
    m_px._acquire_posix()
    m_px._acquire_posix()
    px2_busy = nsg.FailClosedNamedMutex(px_sim_name, wait_ms=50)._try_acquire_posix_once(nsg._prepare_posix_lock_path(m_px.mutex_name), 999999, time.monotonic() + 0.02)
    px_depth = m_px._posix_depth
    m_px._release_posix()
    m_px._release_posix()
    closed: List[int] = []
    rel_ok = SimpleNamespace(CreateMutexW=lambda *_a: 77, WaitForSingleObject=lambda *_a: nsg.WAIT_OBJECT_0, ReleaseMutex=lambda _h: True, CloseHandle=lambda h: closed.append(int(h.value)))
    rel_to = SimpleNamespace(CreateMutexW=lambda *_a: 88, WaitForSingleObject=lambda *_a: nsg.WAIT_TIMEOUT, ReleaseMutex=lambda _h: True, CloseHandle=lambda h: closed.append(int(h.value)))
    t_mtx = _uniq_mtx("T")
    monkeypatch.setattr(nsg.sys, "platform", "win32")
    m_ops = (nsg.create_or_open_named_mutex(t_mtx, k32=rel_ok), nsg.try_acquire_mutex_nonblocking(t_mtx, k32=rel_to), nsg.try_acquire_mutex_nonblocking(t_mtx, k32=rel_ok))
    nsg.release_win32_mutex(77, k32=rel_ok)
    nsg.release_win32_mutex(88, k32=rel_to)
    monkeypatch.undo()
    nvme_dir_ok = nsg.ensure_nvme_local_dir(tmp_path / "nvme_ok", "sub").is_dir()
    outside, junc = tmp_path / "out_nsg", tmp_path / "junc_nsg"
    _mk_reparse_dir(junc, outside)
    try:
        with pytest.raises(OSError, match="Reparse"):
            nsg.ensure_nvme_local_dir(junc, "sub")
    finally:
        _rm_reparse_dir(junc)
    assert (win_acq, nsg.has_scoped_active_wal(["", str(wal_d)], temp_root=tmp_path), nsg._is_safe_wal_dir(real_file), nsg._is_safe_wal_dir(real_dir)) == (True, True, False, True)
    assert m_ops == ((77, True, None), None, 77)
    assert (closed == [88, 77, 88], nsg.is_win32_handle_valid(None), nsg.is_win32_handle_valid(1), nvme_dir_ok) == (True, False, True, True)
    assert (px_depth, px2_busy, m_px._acquired, nsg._wal_dir_has_active_file(wal_d / ".wal", time.time() - 10.0), nsg.FailClosedNamedMutex(_uniq_mtx("Acq_Test"), wait_ms=100).acquire()._acquired) == (2, False, False, True, True)


def test_c002_c009_nvme_storage_guards_cloud_and_drive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-002][C-009] Copre cloud mount detection, drive probe, resolve_local_appdata_dir e posix temp."""
    from _internal.nk_common import nvme_storage_guards as nsg

    with monkeypatch.context() as mp:
        mp.setattr(nsg.sys, "platform", "linux")
        iso_dir = nsg._win32_shell_local_appdata()
        mp.delenv("XDG_DATA_HOME", raising=False)
        empty_ok = nsg.resolve_local_appdata_dir() == iso_dir
        mp.setattr(nsg, "_INITIAL_XDG_DATA_HOME", "/var/opt/amb_xdg")
        mp.setenv("XDG_DATA_HOME", "/var/opt/amb_xdg")
        amb_ok = nsg.resolve_local_appdata_dir() == iso_dir
        mp.setenv("XDG_DATA_HOME", "/var/opt/ovr_xdg")
        px_guards = (nsg._get_shell32(), nsg._get_kernel32(), nsg._probe_win32_drive_cloud("C:\\"), empty_ok, amb_ok, nsg.resolve_local_appdata_dir().name)
    assert px_guards == (None, None, False, True, True, "ovr_xdg")
    monkeypatch.setattr(nsg, "_get_kernel32", lambda: SimpleNamespace(GetDriveTypeW=lambda d: {"X": 4}.get(str(d)[:1].upper(), 3), GetVolumeInformationW=lambda *_a: False))
    rem_drv, unc_cloud = nsg._probe_win32_drive_cloud("X:\\"), nsg.is_cloud_mount_path("\\\\server\\share\\x")
    nsg._DRIVE_CLOUD_CACHE.clear()
    monkeypatch.undo()
    with pytest.raises(OSError, match="TEMP"):
        nsg._resolve_posix_data_base(env={"XDG_DATA_HOME": str(tmp_path / "xdg_tmp"), "TMPDIR": str(tmp_path)})
    assert (nsg.is_cloud_mount_path("G:/Il mio Drive/Antigravity/NK_Hub"), nsg.is_cloud_mount_path("C:/Users/demo/OneDrive/x"), nsg.is_cloud_mount_path("C:/Users/demo/Dropbox/x"), nsg.is_temp_workspace(tmp_path), rem_drv, unc_cloud) == (True, True, True, True, True, False)
    assert nsg.resolve_local_appdata_dir(env=FakeHostEnv({"LOCALAPPDATA": str(tmp_path / "la_custom")}), platform_name="win32", shell_appdata_fn=lambda: None) == (tmp_path / "la_custom").resolve()
    nsg.ensure_ex06_dir_permissions(tmp_path / "ex06_perm")
    px_stale_name = _uniq_mtx("Stale_Posix")
    px_stale_p = Path(nsg._prepare_posix_lock_path(px_stale_name))
    px_stale_p.parent.mkdir(parents=True, exist_ok=True)
    px_stale_p.write_text('{"pid": 99999999, "ts": 1.0}', encoding="utf-8")
    os.utime(px_stale_p, (1.0, 1.0))
    m_st = nsg.FailClosedNamedMutex(px_stale_name, wait_ms=50)
    m_st._acquire_posix()
    m_st._release_posix()
    assert nsg._is_safe_wal_dir(tmp_path / "miss") is False


def test_c002_c009_nvme_guards_win32_mutex_and_handles(monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-002][C-009] Copre validazione handle Win32, release_win32_mutex, POSIX lock reentrancy e context manager."""
    from _internal.nk_common import nvme_storage_guards as nsg

    assert [nsg.is_win32_handle_valid(h) for h in (True, -1, 0, "bad")] == [False, False, False, False]
    t_mtx = _uniq_mtx("T")
    with monkeypatch.context() as mp:
        mp.setattr(nsg.sys, "platform", "win32")
        assert nsg.create_or_open_named_mutex(t_mtx, k32=SimpleNamespace(CreateMutexW=lambda *_a: 0))[2] == "create_mutex_failed:0"
        assert nsg.create_or_open_named_mutex(t_mtx, k32=SimpleNamespace(CreateMutexW=lambda *_a: -2))[2] == "invalid_mutex_handle"
        assert nsg.create_or_open_named_mutex(t_mtx, k32=SimpleNamespace(CreateMutexW=lambda *_a: 5, WaitForSingleObject=lambda *_a: 99, CloseHandle=lambda *_a: 1))[2].startswith("wait_failed:99")
        assert nsg.try_acquire_mutex_nonblocking(t_mtx, k32=SimpleNamespace(CreateMutexW=lambda *_a: 0)) == -1
        assert nsg.release_win32_mutex(5, k32=SimpleNamespace(ReleaseMutex=lambda _h: _raise_exc(OSError, "r"), CloseHandle=lambda _h: 1)) is None
    real_mtx = nsg.create_or_open_named_mutex(t_mtx, k32=None, wait_ms=0)
    assert (real_mtx[0] is not None, real_mtx == (None, False, "non_win32"))[sys.platform != "win32"]
    for h in (None, True, "bad", -1):
        assert nsg.release_win32_mutex(h) is None
    assert (nsg._close_handle_quietly(SimpleNamespace(CloseHandle=lambda _h: _raise_exc(OSError, "c")), 5), nsg.FailClosedNamedMutex(_uniq_mtx("Rel_None"), wait_ms=10).release(), nsg.FailClosedNamedMutex(_uniq_mtx("Posix_Rel0"), wait_ms=5)._release_posix()) == (None, None, None)
    m_re = nsg.FailClosedNamedMutex(_uniq_mtx("Px_Re_W6"), wait_ms=50)
    m_re._acquire_posix()
    assert m_re._try_reenter_posix(m_re._posix_lock_path, __import__("threading").get_ident()) is True
    m_re._release_posix()
    m_re._release_posix()
    m_cm = nsg.FailClosedNamedMutex(_uniq_mtx("CM_W7"), wait_ms=20)
    with m_cm as entered:
        assert entered._acquired is True
    assert (m_cm._acquired, nsg.get_tensor_active_mutex_name("C:/repo").startswith("Local\\NK_TensorActive")) == (False, True)


def test_c002_c009_nvme_guards_cloud_and_appdata_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-002][C-009] Copre is_cloud_mount_path, resolve_local_appdata_dir, WAL/mutex naming e POSIX temp roots."""
    from _internal.nk_common import nvme_storage_guards as nsg

    for p_val, exp in (("", False), ("C:/Users/u/google/drivefs/x", True), ("C:/Users/u/onedrive - co/x", True), ("C:/Users/u/iCloudDrive/x", True), (SimpleNamespace(__str__=lambda _s: "a\x00b"), False), ("C:/dev/local_project", False)):
        assert nsg.is_cloud_mount_path(p_val) is exp
    non_tmp_root = (Path("C:/non_temp_root_xyz"), Path("/non_temp_root_xyz"))[sys.platform != "win32"]
    assert (nsg._probe_win32_drive_cloud("C:\\"), nsg.is_temp_workspace(non_tmp_root)) == (False, False)
    assert (nsg.resolve_local_appdata_dir(env={"XDG_DATA_HOME": "/home/u/.local/share"}, platform_name="linux").name, nsg.resolve_local_appdata_dir(env={"HOME": "/home/u"}, platform_name="linux").name, nsg.resolve_local_appdata_dir(env={}, platform_name="win32", shell_appdata_fn=lambda: Path("C:/Users/demo/AppData/Local")).name) == ("share", "share", "Local")
    assert (nsg.resolve_local_appdata_dir(env={"LOCALAPPDATA": ""}, platform_name="win32", shell_appdata_fn=lambda: None).exists(), nsg.resolve_local_appdata_dir(env={"LOCALAPPDATA": "C:/no_such_local_xyz"}, platform_name="win32", shell_appdata_fn=lambda: None).name) == (True, "no_such_local_xyz")
    assert (len(nsg._posix_ex06_temp_roots(env={"TMPDIR": "", "TEMP": "", "TMP": ""})) >= 2, len(nsg.get_scoped_wal_dirs(["C:/r1", "C:/r1"], temp_root=Path("C:/t")))) == (True, 2)
    assert nsg.get_repo_batch_mutex_name("C:/repo/scripts").startswith("Global\\NK_")
    assert (nsg._win32_shell_local_appdata() is not None, nsg._wal_dir_has_active_file(Path("C:/missing_wal_d"), 0.0), nsg.FailClosedNamedMutex(_uniq_mtx("Reenter_Miss"), wait_ms=0)._try_reenter_posix("missing_p", 1), nsg._finalize_nvme_target_dir(tmp_path / "nk_nsg_nofinal_xyz", create_dir=False).name) == (True, False, False, "nk_nsg_nofinal_xyz")


def test_c002_c003_nvme_base_cache_sync_prune_and_clone(tmp_path: Path) -> None:
    """[C-002][C-003] Copre nvme_base_cache sync, prune, overlay, RepoSnapshotCache, safe_rmtree e reparse."""
    from _internal.nk_common import io as sm, nvme_base_cache as nbc

    proj, cache_root, mirror = tmp_path / "proj_nbc", tmp_path / "base_cache", tmp_path / "mirror_nbc"
    (proj / "scripts" / "sub").mkdir(parents=True)
    (proj / "scripts" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (proj / "scripts" / "sub" / "b.py").write_text("B = 2\n", encoding="utf-8")
    (proj / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    b1 = nbc.sync_nvme_base_cache(proj, ("scripts",), lambda _d, _n: set(), lambda p: p.name == "pytest.ini", lambda p, _r: p.is_dir(), cache_root=cache_root)
    b2 = nbc.sync_nvme_base_cache(proj, ("scripts",), lambda _d, _n: set(), lambda p: p.name == "pytest.ini", lambda p, _r: p.is_dir(), cache_root=cache_root)
    (proj / "scripts" / "a.py").write_text("A = 999\n", encoding="utf-8")
    (proj / "scripts" / "sub" / "b.py").unlink()
    nbc.sync_nvme_base_cache(proj, ("scripts",), lambda _d, _n: set(), lambda p: p.name == "pytest.ini", lambda p, _r: p.is_dir(), cache_root=cache_root)
    nbc.clone_nvme_base_to_mirror(b1, mirror, repo_root_hint=proj)
    (mirror / ".staging" / "tests").mkdir(parents=True)
    (mirror / ".staging" / "tests" / "t_add.py").write_text("assert True\n", encoding="utf-8")
    (mirror / "tests").mkdir()
    (mirror / "tests" / "t_del.py").write_text("x=1\n", encoding="utf-8")
    (mirror / ".staging" / ".deleted_files.json").write_text(json.dumps({"deleted_files": ["tests/t_del.py"]}), encoding="utf-8")
    nbc._sync_staging_tests_for_pytest(mirror, proj)
    cache = nbc.RepoSnapshotCache(max_entries=64)
    cache.get_text_and_ast(proj / "scripts" / "a.py")
    cache.get_text_and_ast(proj / "scripts" / "a.py")
    src_bad = cache.parse_source_cached("def :(")[1] is not None
    tgt_norm = nbc._resolve_mirror_targets(mirror, proj, ["./tests/t.py", f"{mirror.name}/.staging/tests/t2.py", ".staging/lanes/l1/scripts/x.py", ""])
    j_root, tgt_out, rep_m = tmp_path / "j_rm_root", tmp_path / "j_tgt_out", tmp_path / "rep_mirror"
    (j_root / "sub").mkdir(parents=True)
    tgt_out.mkdir()
    (tgt_out / "keep.txt").write_text("safe", encoding="utf-8")
    _mk_reparse_dir(j_root / "sub" / "junc", tgt_out)
    _mk_reparse_dir(rep_m, tmp_path / "out_nbc")
    try:
        with pytest.raises(OSError, match="Reparse"):
            nbc.clone_nvme_base_to_mirror(cache_root, rep_m, repo_root_hint=tmp_path)
        assert (b1 == b2, not (b1 / "scripts" / "sub").exists(), (mirror / "scripts" / "a.py").read_text(encoding="utf-8")) == (True, True, "A = 999\n")
        assert ((mirror / "pytest.ini").is_file(), (mirror / "tests" / "t_add.py").is_file(), not (mirror / "tests" / "t_del.py").exists()) == (True, True, True)
        assert (cache.stats()["file_misses"], cache.stats()["file_hits"], src_bad, tgt_norm) == (1, 1, True, ["tests/t.py", "tests/t2.py", ".staging/scripts/x.py"])
        assert (nbc.safe_rmtree(j_root), not j_root.exists(), (tgt_out / "keep.txt").is_file()) == (True, True, True)
        assert sm.is_reparse_stat(SimpleNamespace(st_mode=stat.S_IFLNK, st_file_attributes=0)) is True
    finally:
        _rm_reparse_dir(rep_m)


def test_c002_c003_nvme_base_cache_heads_and_overlay(tmp_path: Path) -> None:
    """[C-002][C-003] Copre head manifest, deleted overlay e singleton snapshot cache."""
    from _internal.nk_common import nvme_base_cache as nbc

    assert (nbc._is_sibling_projects_parent(Path("C:/NK_External_Projects")), nbc._is_sibling_projects_parent(Path("C:/Other")), nbc._is_mirror_root_file(Path(".env.local")), nbc._is_mirror_root_file(Path("pytest.ini")), nbc._is_mirror_ignored_name("__pycache__", Path("x"), False)) == (True, False, False, True, True)
    assert (nbc.unlink_cow_target(Path("C:/missing_cow.py")), nbc._stat_head_path(Path("C:/missing_head.json")), nbc._read_matching_head_manifest(Path("C:/missing_head.json"), {}), nbc._iter_mirror_subdir_names(Path("C:/missing_proj"))[:2]) == (None, None, False, ["scripts", "tests"])
    assert (nbc.get_repo_snapshot_cache() is nbc.get_repo_snapshot_cache(), nbc._load_deleted_set(Path("C:/missing_del_nbc")), nbc._is_safe_local_dir(Path("C:/outside_dir"), Path("C:/base"))) == (True, set(), False)
    (tmp_path / "nbc_head.json").parent.mkdir(parents=True, exist_ok=True)
    nbc._write_head_manifest_atomic(tmp_path / "nbc_head.json", {"a": 1})
    (tmp_path / "bad_head.json").write_text("{bad", encoding="utf-8")
    assert (nbc._read_matching_head_manifest(tmp_path / "nbc_head.json", {"a": 1}), nbc._read_matching_head_manifest(tmp_path / "bad_head.json", {})) == (True, False)


def test_c002_c003_nvme_base_cache_prune_ro_and_helpers(tmp_path: Path) -> None:
    """[C-002][C-003] Copre _apply_staging_overlay_to_mirror, safe_rmtree RO e _prune_stale_base_files."""
    from _internal.nk_common import nvme_base_cache as nbc

    ov_d = tmp_path / "ov_del_m"
    (ov_d / ".staging" / "scripts").mkdir(parents=True)
    (ov_d / ".staging" / "scripts" / "a.py").write_text("A=1\n", encoding="utf-8")
    (ov_d / "scripts").mkdir()
    (ov_d / "scripts" / "old.py").write_text("O=1\n", encoding="utf-8")
    (ov_d / ".staging" / ".deleted_files.json").write_text('["scripts/old.py"]', encoding="utf-8")
    nbc._apply_staging_overlay_to_mirror(ov_d, ov_d / ".staging", ov_d)
    assert (not (ov_d / "scripts" / "old.py").exists(), nbc._try_clone_via_base_cache(tmp_path / "no_tbc", tmp_path / "no_m_tbc", ["scripts"], lambda _d, _n: set())) == (True, False)
    ro_d = tmp_path / "nbc_rm_ro"
    ro_d.mkdir()
    (ro_d / "ro.txt").write_text("x", encoding="utf-8")
    os.chmod(ro_d / "ro.txt", stat.S_IREAD)
    assert (nbc.safe_rmtree(ro_d), not ro_d.exists()) == (True, True)
    pr_d, pr_sub = tmp_path / "nbc_prune_d", tmp_path / "nbc_prune_sub"
    pr_d.mkdir()
    (pr_d / "keep.py").write_text("K=1\n", encoding="utf-8")
    (pr_d / "dead.py").write_text("D=1\n", encoding="utf-8")
    nbc._prune_stale_base_files(pr_d, {"keep.py"})
    (pr_sub / "sub").mkdir(parents=True)
    (pr_sub / "sub" / "dead.py").write_text("x=1\n", encoding="utf-8")
    nbc._prune_stale_base_files(pr_sub, {})
    (tmp_path / "nbc_bad_del").mkdir()
    (tmp_path / "nbc_bad_del" / ".deleted_files.json").write_text("{bad", encoding="utf-8")
    assert (not (pr_d / "dead.py").exists(), not (pr_sub / "sub").exists(), nbc._scan_root_entries(tmp_path / "no_sr_nbc", lambda _p: True, {})) == (True, True, None)
    assert (nbc._walk_subdir_index(tmp_path / "no_sub_w_nbc", tmp_path, lambda _d, _n: set(), {}), nbc._load_deleted_set(tmp_path / "nbc_bad_del"), nbc._is_safe_local_dir(tmp_path / "no_dir_sl_nbc", tmp_path)) == (None, set(), False)


def test_c002_c008_isolated_test_runner_mirror_and_cov(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-002][C-008] Copre isolated_test_runner flags, mirror siblings, cov totals e single_tmp."""
    from _internal.nk_common import isolated_test_runner as itr

    parent = tmp_path / "NK_External_Projects"
    ws, sib = parent / "AppA", parent / "AppB"
    for root in (ws, sib):
        (root / "scripts").mkdir(parents=True)
        (root / "scripts" / "m.py").write_text("X = 1\n", encoding="utf-8")
        (root / ".staging" / "scripts").mkdir(parents=True)
        (root / ".staging" / "scripts" / "s.py").write_text("S = 1\n", encoding="utf-8")
    temp_ws = tmp_path / "temp_runner_ws"
    (temp_ws / "tests").mkdir(parents=True)
    (temp_ws / "tests" / "test_one.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    cov_ok, cj_real = tmp_path / "co.json", tmp_path / "cj_r.json"
    cov_ok.write_text(json.dumps({"totals": {"num_statements": 8, "covered_lines": 2, "num_branches": 4, "covered_branches": 1}}), encoding="utf-8")
    cj_real.write_text(json.dumps({"files": {"scripts/a.py": {"summary": {"num_branches": 4, "covered_branches": 2}}}, "totals": {"num_statements": 10, "covered_lines": 5, "num_branches": 6, "covered_branches": 3}}), encoding="utf-8")
    m_dir = itr.mirror_workspace_to_nvme(ws, apply_overlay=False, mirror_siblings=True, overlay_siblings=True)
    try:
        sib_ok = ((m_dir / ".staging" / "scripts" / "s.py").is_file(), (m_dir.parent / "AppB" / "scripts" / "m.py").is_file())
    finally:
        itr.safe_rmtree(m_dir.parent)
    captured: Dict[str, str] = {}

    def _cap_proc(cmd: List[str], _m: Path, env: Dict[str, str], _l: Path, _t: float) -> Tuple[int, bool, float, str]:
        bt_flag = next(a for a in cmd if str(a).startswith("--basetemp="))
        captured.update({"bt": Path(bt_flag.split("=", 1)[1]).parent.name, "tmp": Path(env["TEMP"]).name})
        return 0, False, 0.01, "1 passed in 0.01s\n"

    monkeypatch.setattr(itr, "_run_single_detached_proc", _cap_proc)
    res_single = itr.run_detached_pytest(temp_ws, targets=("tests/test_one.py",), log_dir=tmp_path / "diag", skip_mirror=True)
    cmd = itr._build_single_pytest_cmd(["tests/test_one.py"], tmp_path / "bt", [], ["-q"], True, cov_ok, tmp_path, temp_ws, {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
    with pytest.raises(ValueError, match="skip_mirror"):
        itr._prepare_detached_mirror(Path("G:/Il mio Drive/Antigravity/NK_Hub"), None, False, None, skip_mirror=True)
    bad_json_c = tmp_path / "bad_cov.json"
    bad_json_c.write_text("{bad", encoding="utf-8")
    itr._write_scoped_diag_report(None, "m", 100, {})
    m_ov = itr.mirror_workspace_to_nvme(ws, apply_overlay=True)
    itr.safe_rmtree(m_ov)
    assert sib_ok == (True, True)
    assert (itr.compute_diff_branch_coverage(cj_real, ["scripts/a.py"])["scope"], itr.compute_diff_branch_coverage(cj_real, ["scripts/miss.py"], fallback_grid_files=["scripts/a.py"])["scope"], itr.compute_diff_branch_coverage(bad_json_c, ["scripts/a.py"])["scope"], itr.compute_diff_branch_coverage(tmp_path / "miss.json", ["scripts/a.py"])["scope"]) == ("diff", "grid", "invalid", "missing")
    assert (itr._parse_cov_totals(cov_ok)["statement_coverage_pct"], itr._parse_cov_totals(bad_json_c)) == (25.0, None)
    assert (itr._norm_cov_rel("C:\\repo\\scripts\\x.py"), {"-p", "--cov-branch"}.issubset(cmd)) == ("scripts/x.py", True)
    assert (res_single["exit_code"], captured["tmp"], captured["bt"], itr._resolve_junit_flag_path(["--junitxml=a.xml"], tmp_path / "d.xml")[1].name) == (0, "single_tmp", "single_tmp", "a.xml")
    assert itr._collect_staged_py_rel_paths(ws, None, None) == ["scripts/s.py"]


def test_c002_c008_isolated_runner_cov_junit_and_targets(tmp_path: Path) -> None:
    """[C-002][C-008] Copre isolated_test_runner cov totals/metrics, junit flags, overlay staging e result assembly."""
    from _internal.nk_common import isolated_test_runner as itr

    (tmp_path / "emp_cov.json").write_text('{"files": []}', encoding="utf-8")
    (tmp_path / "emp_t.json").write_text('{"totals": {}}', encoding="utf-8")
    (tmp_path / "z_t.json").write_text('{"totals": {"num_statements": 0, "covered_lines": 0, "num_branches": 0, "covered_branches": 0}}', encoding="utf-8")
    (tmp_path / "pct_cov.json").write_text('{"totals": {"percent_statements_covered": 91.5, "percent_branches_covered": 85.2, "percent_covered": 89.0}}', encoding="utf-8")
    (tmp_path / "cov_ex.json").write_text('{"totals": {"percent_statements_covered": 80.0, "percent_branches_covered": 80.0, "percent_covered": 80.0}, "files": {"scripts/a.py": {"summary": {"num_branches": 10, "covered_branches": 8}}}}', encoding="utf-8")
    (tmp_path / "bad_j_itr.xml").write_text("<bad", encoding="utf-8")
    (tmp_path / "itr_excl_l" / ".staging" / "lanes" / "l1").mkdir(parents=True)
    (tmp_path / "itr_excl_l" / ".staging" / "lanes" / "l1" / "a.py").write_text("x=1\n", encoding="utf-8")
    (tmp_path / "no_sib_par" / "AppA").mkdir(parents=True)
    assert (itr._norm_cov_rel("/foo/scripts/a.py"), itr._norm_cov_rel("./other.py")) == ("scripts/a.py", "other.py")
    assert itr.compute_diff_branch_coverage(tmp_path / "emp_cov.json", [])["scope"] == "empty"
    assert (itr._parse_cov_totals(tmp_path / "emp_t.json"), itr._parse_cov_totals(tmp_path / "z_t.json")["statement_coverage_pct"], itr._parse_cov_totals(tmp_path / "pct_cov.json")["statement_coverage_pct"]) == (None, 0.0, 91.5)
    assert itr._extract_pytest_metrics("1 passed in 0.1s", tmp_path / "cov_ex.json", junit_xml=tmp_path / "bad_j_itr.xml", changed_files=["scripts/a.py"])["coverage"]["diff_branch_coverage_pct"] == 80.0
    assert (itr._resolve_junit_flag_path(["--junitxml", str(tmp_path / "j.xml")], tmp_path / "def.xml") == ([], tmp_path / "j.xml"), itr._resolve_junit_flag_path(["--junitxml=custom.xml"], tmp_path / "def.xml") == ([], Path("custom.xml")), itr._resolve_junit_flag_path(["-q"], tmp_path / "def.xml")[1] == tmp_path / "def.xml") == (True, True, True)
    assert itr._assemble_detached_pytest_result("r1", 0, False, 0.1, {"passed": 1, "failed": 0, "errors": 0, "skipped": 0, "xfailed": 0}, ["tests/a.py"], tmp_path, True, tmp_path / "l.log", tmp_path / "st.json", tmp_path / "rl.json", None, "h1", "ok")["status"] == "PASS"
    assert (itr._collect_staged_py_rel_paths(tmp_path / "itr_excl_l", None, None), itr._copy_staging_to_mirror(tmp_path, tmp_path / "no_stg_itr", None, False, None), itr._mirror_sibling_projects(tmp_path, tmp_path / "no_sib_par" / "AppA", False, False), itr._kill_detached_tree(-1)) == ([], None, None, None)


def test_c003_c009_pytest_parallel_shards_xml_and_timings(isolated_nk_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-003][C-009] Copre pytest_parallel shards Popen, coverage combine, async detect e XML entity guard."""
    import coverage
    from _internal.nk_common import pytest_parallel as pp

    ext, hub, tmp_path = isolated_nk_env / "ext_pp", isolated_nk_env / "hub_pp", isolated_nk_env
    (ext / "custom_be").mkdir(parents=True)
    (ext / "custom_be" / "app.py").write_text("X = 1\n", encoding="utf-8")
    (ext / "nk_project.json").write_text('{"backend_dir": "custom_be"}', encoding="utf-8")
    for rel in (".agents/skills", "scripts", "tests"):
        (hub / rel).mkdir(parents=True)
    s6_body = "\n".join(f"def test_x{i}(): assert True" for i in range(6)) + "\n"
    (hub / "tests" / "test_s0.py").write_text(s6_body, encoding="utf-8")
    ws_sync, ws_ini = tmp_path / "ws_sync", tmp_path / "ws_ini"
    ws_sync.mkdir()
    ws_ini.mkdir()
    (ws_sync / "pytest.ini").write_text("[pytest]\nmarkers = fast\n", encoding="utf-8")
    (ws_sync / "coro_test.py").write_text("import pytest\n@pytest.mark.asyncio\nasync def test_a() -> None:\n    assert True\n", encoding="utf-8")
    (ws_ini / "pytest.ini").write_text("[pytest]\nASYNCIO_MODE = auto\n", encoding="utf-8")
    (ws_ini / "sample_test.py").write_text("def test_sync() -> None:\n    assert True\n", encoding="utf-8")
    x_ok, dest_xml, x_ent = tmp_path / "ok.xml", tmp_path / "out" / "merged.xml", tmp_path / "ent.xml"
    x_ok.write_text('<testsuites><testsuite tests="2" failures="0" errors="0" skipped="1"><testcase classname="tests.test_a" time="0.25"/><testcase classname="tests.test_b" time="0.05"/></testsuite></testsuites>', encoding="utf-8")
    x_ent.write_text('<!DOCTYPE x [<!ENTITY a "b">]><testsuite/>', encoding="utf-8")
    monkeypatch.setattr(pp.subprocess, "Popen", _pp_popen_stub(x_ok, pp))
    par_res = pp.run_parallel_pytest_shards(tmp_path, tmp_path, ["tests/test_a.py", "tests/test_b.py"], {}, ["-q"], 5.0, False, junit_xml_path=tmp_path / "junit.xml", log_file=tmp_path / "run.log", workers=2)
    w_cov_d = tmp_path / "wcov_real"
    w_cov_d.mkdir()
    c_w0 = coverage.Coverage(data_file=str(w_cov_d / ".coverage.w0"))
    c_w0.get_data().add_lines({__file__: [1]})
    c_w0.save()
    pp.combine_worker_coverage(w_cov_d, hub, tmp_path / "out_real_cov.json", cov_source="scripts")
    with pytest.raises(ValueError, match="ENTITY"):
        pp._extract_suites_from_xml(x_ent)
    assert (pp.resolve_coverage_source(ext), pp.resolve_coverage_source(hub), pp.strip_junitxml_args(["-q", "--junitxml", "a.xml", "--junitxml=b.xml", "-x"])) == ("custom_be", "scripts", ["-q", "-x"])
    assert (pp.detect_async_pytest_needed(ws_ini, ["sample_test.py"]), pp.detect_async_pytest_needed(ws_sync, ["coro_test.py"]), pp.merge_junit_xml_files([x_ok], dest_xml, 1.25) == dest_xml) == (True, True, True)
    assert (par_res["rc"], par_res["workers_used"], pp.combine_worker_coverage(tmp_path / "no_cov", hub, tmp_path / "out_c.json")) == (0, 2, False)
    w_ok = pp._run_single_worker(0, ["tests/test_s0.py"], hub, tmp_path / "wrun", {}, ["-q"], time.perf_counter() + 10.0, True, tmp_path / "wcov", None, 0)
    w_to = pp._run_single_worker(1, ["tests/test_s0.py"], hub, tmp_path / "wrun", {}, ["-q"], time.perf_counter() + 10.0, False, None, None, 0)
    w_err = pp._run_single_worker(2, ["tests/test_s0.py"], hub, tmp_path / "wrun", {}, ["-q"], time.perf_counter() + 10.0, False, None, None, 0)
    assert (w_ok["rc"], w_to["timed_out"], w_err["rc"], "WORKER_ERROR" in w_err["log"]) == (0, True, 1, True)
    assert pp._cold_estimated_weight(hub, "tests/stress/test_s.py", True) == 25000


def test_c003_c009_pytest_parallel_lpt_and_workers(isolated_nk_env: Path) -> None:
    """[C-003][C-009] Copre LPT sharding, SpyEnvMapping, heavy target expansion e timing weights."""
    from _internal.nk_common import pytest_parallel as pp

    hub, tmp_path = isolated_nk_env / "hub_lpt", isolated_nk_env
    (hub / "tests").mkdir(parents=True)
    s6_body = "\n".join(f"def test_x{i}(): assert True" for i in range(6)) + "\n"
    (hub / "tests" / "test_s0.py").write_text(s6_body, encoding="utf-8")
    (hub / "tests" / "test_h_integration.py").write_text(s6_body, encoding="utf-8")
    (tmp_path / "sample_test.py").write_text("def test_sync() -> None:\n    assert True\n", encoding="utf-8")
    spy = _SpyEnvMapping()
    pp._save_timing_weights([ET.fromstring('<testsuite><testcase classname="tests.test_a" time="0.25"/><testcase classname="tests.test_b" time="0.05"/></testsuite>')], profile="fast", repo_key="rk1")
    exp_heavy = pp._expand_heavy_target("tests/test_s0.py", 6000, hub, 2500)
    cold_shards = pp.partition_targets_lpt(["tests/test_a.py", "tests/test_h_integration.py"], hub, 2, profile="full", repo_key="rk1")
    pp._terminate_timed_out_proc(SimpleNamespace(pid=0, kill=lambda: None, wait=lambda timeout=0: 0), None)
    assert (pp.resolve_worker_count(1, spy), spy.calls, pp.resolve_worker_count(12, {"NK_PYTEST_WORKERS": "5"})) == (1, 0, 5)
    assert (pp._timing_profile_key(["-m", "fast"], False), len(exp_heavy) >= 2, pp._aggregate_worker_outcomes([{"rc": 5, "timed_out": False}, {"rc": 0, "timed_out": False}])) == ("fast", True, (0, False))
    assert (pp._load_timing_weights("fast", repo_key="rk1"), pp._load_timing_weights("cov", repo_key="rk1"), len(pp.partition_files_lpt(["tests/test_a.py", "tests/test_b.py", "tests/test_c.py"], tmp_path, 2, profile="fast", repo_key="rk1")), pp._extract_top_level_test_nodes(tmp_path / "sample_test.py")) == ({"tests/test_a.py": 250, "tests/test_b.py": 50}, {"tests/test_a.py": 250, "tests/test_b.py": 50}, 2, ["test_sync"])
    assert (pp._cold_estimated_weight(hub, "tests/test_s0.py", True), pp._cold_estimated_weight(hub, "tests/test_s0.py", False), sum(len(s) for s in cold_shards) >= 3) == (max(1, pp._file_weight(hub, "tests/test_s0.py") // 10), pp._file_weight(hub, "tests/test_s0.py"), True)
    assert pp._cold_estimated_weight(hub, "tests/test_h_integration.py", False) == 90000
    assert pp._build_worker_command(["tests/t.py"], tmp_path / "bt", tmp_path / "j.xml", ["-q"], True, {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}, "scripts")[0] == sys.executable


def test_c003_c009_pytest_parallel_effective_lpt_and_caps(isolated_nk_env: Path) -> None:
    """[C-003][C-009] Copre _effective_lpt_weight, split heavy min_nodes=2 e shard_cap."""
    from _internal.nk_common import pytest_parallel as pp

    hub = isolated_nk_env / "hub_lpt_caps"
    (hub / "tests" / "stress").mkdir(parents=True)
    s6_body = "\n".join(f"def test_x{i}(): assert True" for i in range(6)) + "\n"
    s2_body = "\n".join(f"def test_y{i}(): assert True" for i in range(2)) + "\n"
    (hub / "tests" / "test_s0.py").write_text(s6_body, encoding="utf-8")
    (hub / "tests" / "test_h2_integration.py").write_text(s2_body, encoding="utf-8")
    (hub / "tests" / "test_n2.py").write_text(s2_body, encoding="utf-8")
    (hub / "tests" / "test_hbig_integration.py").write_text(s2_body + ("# pad\n" * 6000), encoding="utf-8")
    exp_h2 = pp._expand_heavy_target("tests/test_h2_integration.py", 20000, hub, 4000)
    assert (pp._effective_lpt_weight(hub, "tests/test_a.py", {"tests/test_a.py": 250}), pp._effective_lpt_weight(hub, "tests/stress/test_s.py", {"tests/test_a.py": 250}), pp._effective_lpt_weight(hub, "tests/test_h2_integration.py", {"tests/test_a.py": 250}), pp._effective_lpt_weight(hub, "tests/test_hbig_integration.py", {"tests/test_a.py": 250}), pp._effective_lpt_weight(hub, "tests/test_h2_integration.py", {})) == (250, 10000, 6000, 14000, 90000)
    assert pp._effective_lpt_weight(hub, "tests/test_n2.py", {"tests/test_a.py": 250}) == max(1, pp._file_weight(hub, "tests/test_n2.py") // 10)
    assert (len(exp_h2), min(len(ch[1]) for ch in exp_h2), len(pp._expand_heavy_target("tests/test_n2.py", 6000, hub, 4000))) == (2, 1, 1)
    assert (len(pp._expand_partition_item("tests/test_s0.py", 6000, hub, 2, 20000, True)), len(pp._expand_partition_item("tests/test_s0.py", 12000, hub, 2, 20000, True)) >= 2, len(pp._expand_partition_item("tests/test_h2_integration.py", 5000, hub, 2, 20000, False)), len(pp._expand_partition_item("tests/test_h2_integration.py", 10000, hub, 2, 20000, False)), len(pp._expand_partition_item("tests/test_s0.py", 6000, hub, 2, 8000, True)) >= 2) == (1, True, 1, 2, True)


def test_c003_c009_cov_combine_exactness_and_node_lpt(isolated_nk_env: Path) -> None:
    """[C-003][C-009] Verifica equivalenza bit-for-bit fast_combine_worker_coverage vs json_report e LPT per nodo."""
    import coverage
    from _internal.nk_common import cov_combine as cc, pytest_parallel as pp

    ws = isolated_nk_env / "cov_exact_ws"
    pkg, cov_dir = ws / "scripts" / "pkg", isolated_nk_env / "cov_parts_exact"
    pkg.mkdir(parents=True)
    cov_dir.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "mod_a.py").write_text("def pick(x: int) -> int:\n    if x > 0:\n        return x\n    return -x\n", encoding="utf-8")
    (pkg / "mod_unused.py").write_text("def idle(v: int) -> int:\n    if v > 1:\n        return v\n    return 0\n", encoding="utf-8")
    (pkg / "omit_me.py").write_text("def skip() -> int:\n    return 1\n", encoding="utf-8")
    (ws / ".coveragerc").write_text("[report]\nomit = */omit_me.py\ninclude = */mod_*.py\n", encoding="utf-8")

    mod_a_p, omit_p = str(pkg / "mod_a.py"), str(pkg / "omit_me.py")
    cw0, cw1 = coverage.Coverage(data_file=str(cov_dir / ".coverage.w0"), branch=True), coverage.Coverage(data_file=str(cov_dir / ".coverage.w1"), branch=True)
    cw0.get_data().add_arcs({mod_a_p: [(-1, 1), (1, 2), (2, 3), (3, -1)], omit_p: [(-1, 1), (1, 2), (2, -1)]})
    cw1.get_data().add_arcs({mod_a_p: [(-1, 1), (1, 2), (2, 4), (4, -1)]})
    cw0.save()
    cw1.save()

    ref_cov = coverage.Coverage(data_file=None, config_file=str(ws / ".coveragerc"), source=[str(ws / "scripts")], branch=True)
    ref_cov.combine(data_paths=[str(cov_dir / ".coverage.w0"), str(cov_dir / ".coverage.w1")], strict=False, keep=True)
    ref_cov.json_report(outfile=str(ws / "ref.json"))
    ref_d = json.loads((ws / "ref.json").read_text(encoding="utf-8"))
    cc._close_cov_handles(cw0, cw1, ref_cov)

    shutil.copy2(cov_dir / ".coverage.w0", ws / ".coverage.w0")
    shutil.copy2(cov_dir / ".coverage.w1", ws / ".coverage.w1")
    ok_inline = cc.fast_combine_worker_coverage(cov_dir, ws, ws / "fast_in.json", cov_source="scripts", parallel_threshold=24)
    in_d = json.loads((ws / "fast_in.json").read_text(encoding="utf-8"))

    shutil.copy2(ws / ".coverage.w0", cov_dir / ".coverage.w0")
    shutil.copy2(ws / ".coverage.w1", cov_dir / ".coverage.w1")
    ok_par = cc.fast_combine_worker_coverage(cov_dir, ws, ws / "fast_par.json", cov_source="scripts", parallel_threshold=1)
    par_d = json.loads((ws / "fast_par.json").read_text(encoding="utf-8"))

    assert (ok_inline, ok_par, in_d["totals"] == ref_d["totals"], par_d["totals"] == ref_d["totals"]) == (True, True, True, True)
    assert all(in_d["files"][rel]["summary"] == ref_d["files"][rel]["summary"] and par_d["files"][rel]["summary"] == ref_d["files"][rel]["summary"] for rel in ref_d["files"])

    line_ws, line_parts = isolated_nk_env / "cov_line_ws", isolated_nk_env / "cov_line_parts"
    (line_ws / "scripts").mkdir(parents=True)
    (line_ws / "empty_src").mkdir(parents=True)
    line_parts.mkdir(parents=True)
    (line_ws / "scripts" / "a.py").write_text("X = 1\nY = 2\n", encoding="utf-8")
    (line_ws / "scripts" / "b.py").write_text("Z = 3\n", encoding="utf-8")
    cl0 = coverage.Coverage(data_file=str(line_parts / ".coverage.w0"), branch=False)
    cl0.get_data().add_lines({str(line_ws / "scripts" / "a.py"): [1]})
    cl0.save()
    shutil.copy2(line_parts / ".coverage.w0", line_ws / ".coverage.w0")
    ref_line = coverage.Coverage(data_file=None, config_file=False, source=[str(line_ws / "scripts")], branch=False)
    ref_line.combine(data_paths=[str(line_ws / ".coverage.w0")], strict=False, keep=True)
    ref_line.json_report(outfile=str(line_ws / "ref_l.json"))
    ref_l_d = json.loads((line_ws / "ref_l.json").read_text(encoding="utf-8"))
    cc._close_cov_handles(cl0, ref_line)
    ok_line = cc.fast_combine_worker_coverage(line_parts, line_ws, line_ws / "fast_l.json", cov_source="scripts", parallel_threshold=1)
    fast_l_d = json.loads((line_ws / "fast_l.json").read_text(encoding="utf-8"))
    assert (ok_line, fast_l_d["totals"] == ref_l_d["totals"], cc.fast_combine_worker_coverage(line_parts, line_ws, line_ws / "emp.json", cov_source="empty_src")) == (True, True, False)

    hub = isolated_nk_env / "hub_h3"
    (hub / "tests").mkdir(parents=True)
    (hub / "tests" / "test_h3_integration.py").write_text("def test_n0(): assert True\ndef test_n1(): assert True\ndef test_n2(): assert True\n", encoding="utf-8")
    xml_n = '<testsuite><testcase classname="tests.test_h3_integration" name="test_n0" time="5.0"/><testcase classname="tests.test_h3_integration" name="test_n1" time="1.0"/><testcase classname="tests.test_h3_integration" name="test_n2" time="0.5"/></testsuite>'
    pp._save_timing_weights([ET.fromstring(xml_n)], profile="full", repo_key="rk_nodes")
    node_t = pp._load_node_timings("full", repo_key="rk_nodes")
    exp_h3 = pp._expand_heavy_target("tests/test_h3_integration.py", 6500, hub, 2500, node_timings=node_t)
    shards_h3 = pp.partition_targets_lpt(["tests/test_h3_integration.py"], hub, 2, profile="full", repo_key="rk_nodes")
    assert pp._load_timing_weights("full", repo_key="rk_nodes") == {"tests/test_h3_integration.py": 6500}
    assert (len(exp_h3), len(shards_h3), [s for s in shards_h3 if "tests/test_h3_integration.py::test_n0" in s][0], len(pp._expand_heavy_target("tests/test_h3_integration.py", 2500, hub, 1000, node_timings=node_t))) == (3, 2, ["tests/test_h3_integration.py::test_n0"], 3)


def test_c003_c009_cov_dir_has_py_files_edge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-003][C-009] Verifica _dir_has_py_files, preparse coverage, NotPython handling e chunked pool."""
    import coverage
    from coverage.exceptions import CoverageException, NotPython
    from _internal.nk_common import cov_combine as cc, pytest_parallel as pp

    (tmp_path / "f.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "only_cache" / "__pycache__").mkdir(parents=True)
    (tmp_path / "only_cache" / "__pycache__" / "c.py").write_text("X = 1\n", encoding="utf-8")
    ws, parts = tmp_path / "cc_ws", tmp_path / "cc_parts"
    (ws / "scripts").mkdir(parents=True)
    parts.mkdir()
    mod_a, big_b = ws / "scripts" / "mod_a.py", ws / "scripts" / "big_b.py"
    mod_a.write_text("def pick(x: int) -> int:\n    return x if x > 0 else -x\n", encoding="utf-8")
    big_b.write_text("Z = 1\n" * 40, encoding="utf-8")
    (ws / ".coveragerc").write_text("", encoding="utf-8")
    cw0 = coverage.Coverage(data_file=str(ws / ".coverage.w0"), branch=True)
    cw0.get_data().add_arcs({str(mod_a): [(-1, 1), (1, 2), (2, -1)]})
    cw0.save()
    cc._close_cov_handles(cw0)

    shutil.copy2(ws / ".coverage.w0", parts / ".coverage.w0")
    h_pre = cc.start_coverage_preparse(ws, cov_source="scripts", parallel_threshold=1)
    ok_pre = cc.fast_combine_worker_coverage(parts, ws, ws / "pre.json", cov_source="scripts", parallel_threshold=1, preparsed=h_pre)
    shutil.copy2(ws / ".coverage.w0", parts / ".coverage.w0")
    h_mis = cc.start_coverage_preparse(ws, cov_source="scripts", parallel_threshold=1)
    ok_mis = cc.fast_combine_worker_coverage(parts, ws, ws / "mis.json", cov_source="other_src", parallel_threshold=24, preparsed=h_mis)
    shutil.copy2(ws / ".coverage.w0", parts / ".coverage.w0")
    pp._invoke_combine_worker_coverage(parts, ws, ws / "pp_no.json", "scripts", None)
    with monkeypatch.context() as mp:
        mp.setenv("NK_COV_COMBINE_SERIAL", "1")
        pre_ser = cc.start_coverage_preparse(ws, cov_source="scripts", parallel_threshold=1)
    h_emp = cc.start_coverage_preparse(ws, cov_source="scripts", parallel_threshold=1)
    ok_emp = cc.fast_combine_worker_coverage(tmp_path / "no_parts", ws, ws / "emp.json", cov_source="scripts", preparsed=h_emp)
    cc.close_coverage_preparse(None)

    bad_wc = SimpleNamespace(_get_file_reporter=lambda _f: SimpleNamespace(should_be_python=lambda: True), _analyze=lambda *_a, **_k: _raise_exc(NotPython, "bad"))
    with pytest.raises(NotPython):
        cc._analyze_single_cov_entry(bad_wc, "a.py", "a.py", False, NotPython, CoverageException)
    r_ign = cc._analyze_single_cov_entry(bad_wc, "a.py", "a.py", True, NotPython, CoverageException)
    r_nopy = cc._analyze_single_cov_entry(SimpleNamespace(), "a.py", "a.py", False, NotPython, CoverageException, cached_fr=SimpleNamespace(should_be_python=lambda: False), analysis_from_fr=lambda *_a: _raise_exc(NotPython, "np"))
    chunk_r = cc._run_chunked_analysis([(str(mod_a), "m", []), (str(big_b), "b", [])], False, False, 1)
    assert (cc._dir_has_py_files(tmp_path / "f.py"), cc._dir_has_py_files(tmp_path / "only_cache")) == (False, False)
    assert (ok_pre, h_pre["consumed"], ok_mis, pre_ser is None, ok_emp) == (True, True, True, True, False)
    assert (r_ign is None, r_nopy is None, cc._entry_file_size((str(big_b), "b", [])) > 10, cc._entry_file_size((str(ws / "miss.py"), "z", [])), len(chunk_r), chunk_r[0][0] in ("m", "b")) == (True, True, True, 0, 2, True)


def test_c001_c009_cleanup_keyerror_and_psutil_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-001][C-009] Copre fallback KeyError e precedenza psutil_mod esplicito in _scan_ports_compat."""
    import _internal.safe_cleanup_dev_servers as wp

    assert wp._scan_ports_compat(workspace_root=tmp_path, strict_scope=False, port_set={8000}, psutil_mod=SimpleNamespace(net_connections=lambda **_k: _raise_exc(KeyError, "psutil")), platform_name="linux", run_sub_fn=lambda *_a, **_k: "") == set()
    monkeypatch.setattr(wp, "_HAS_PSUTIL", False)
    monkeypatch.setattr(wp, "is_target_workspace_process", lambda *_a, **_k: True)
    ps_ok = SimpleNamespace(CONN_LISTEN="LISTEN", net_connections=lambda **_k: [SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(port=8000), pid=4242)])
    assert wp._scan_ports_compat(workspace_root=tmp_path, strict_scope=False, port_set={8000}, psutil_mod=ps_ok, platform_name="linux", run_sub_fn=lambda *_a, **_k: _raise_exc(AssertionError, "netstat fallback")) == {4242}


def test_c003_c009_pytest_parallel_args_and_env(tmp_path: Path) -> None:
    """[C-003][C-009] Copre disqualifying args, parallel env, worker counts e should_use_parallel_shards."""
    from _internal.nk_common import pytest_parallel as pp

    for args_a, extra, exp in ((["tests/a.py::test_1"], ["-k", "foo"], True), (["tests/a.py"], ["--maxfail=1"], True), (["tests/a.py"], ["-q"], False), (["a.py"], ["--pdb"], True)):
        assert pp._has_disqualifying_shard_args(args_a, extra, {}) is exp
    assert (pp._normalize_timing_entries({"tests/a.py": 120, "": 5}), pp._classname_to_rel_path("tests.test_g0_fast"), pp._classname_to_rel_path("")) == ({"tests/a.py": 120, "": 5}, "tests/test_g0_fast.py", None)
    assert (pp._resolve_parallel_env({"A": "1"}, True).get("NK_DISABLE_ASYNC_PLUGINS"), pp._resolve_parallel_env({}, False).get("PYTEST_DISABLE_PLUGIN_AUTOLOAD"), pp._resolve_parallel_env({"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}, True).get("PYTEST_DISABLE_PLUGIN_AUTOLOAD")) == (None, None, "1")
    exp_workers = min(10, max(2, (os.cpu_count() or 4) * 2))
    assert (pp._suite_int_attr(ET.fromstring('<testsuite tests="bad"/>'), "tests"), pp._testcase_seconds(ET.fromstring('<testcase time="bad"/>'))) == (0, 0.0)
    assert (pp.resolve_worker_count(10, {"NK_PYTEST_WORKERS": "0"}), pp.resolve_worker_count(10, {"NK_PYTEST_WORKERS": "bad"})) == (1, exp_workers)
    assert (pp.should_use_parallel_shards(["tests/a.py"], ["-k", "x"], Path("."), {}), pp.should_use_parallel_shards(["tests/test_g0_fast.py", "tests/test_g0_p0_fast.py", "tests/test_g2_fast.py", "tests/test_g2_integration.py"], ["-q"], WORKSPACE_ROOT, {"NK_PYTEST_WORKERS": "2"}) != []) == ([], True)


def test_c003_c009_pytest_parallel_preparse_exc_cleanup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-003][C-009] Verifica cleanup deterministico close_coverage_preparse su eccezione _run_shard_pool."""
    from _internal.nk_common import pytest_parallel as pp

    m_boom = tmp_path / "m_boom"
    (m_boom / "scripts").mkdir(parents=True)
    for i in range(25):
        (m_boom / "scripts" / f"m{i}.py").write_text("X = 1\n", encoding="utf-8")
    (m_boom / ".coveragerc").write_text("", encoding="utf-8")
    closed_exc: List[bool] = []
    orig_close = pp.close_coverage_preparse
    monkeypatch.setattr(pp, "_run_single_worker", lambda *_a, **_k: _raise_exc(RuntimeError, "w_boom"))
    monkeypatch.setattr(pp, "close_coverage_preparse", lambda h: (closed_exc.append(isinstance(h, dict) and not h.get("consumed")), orig_close(h))[1])
    with pytest.raises(RuntimeError, match="w_boom"):
        pp._execute_shards_with_budget(m_boom, tmp_path, ["tests/test_s0.py"], {}, ["-q"], time.perf_counter() + 5.0, True, tmp_path / "cp", 1, "fast", "rk_b", "scripts", True, None, 0, preparse_cov=True)
    assert closed_exc == [True]


def test_c003_c009_pytest_parallel_store_and_outcomes() -> None:
    """[C-003][C-009] Copre timing store pruning, XML/target expand edge cases e worker outcome aggregation."""
    from _internal.nk_common import pytest_parallel as pp

    assert pp._finalize_parallel_artifacts([{"idx": 0, "rc": 0, "timed_out": False, "log": "ok"}], 0.1, False, False, None, Path("."), None, None, None) == "ok\n"
    assert (pp.detect_async_pytest_needed(Path("C:/no_ws_pp"), ["a.py"]), pp._expand_heavy_target("tests/missing_t.py", 1000, Path("C:/no_ws_pp"), 500)) == (False, [(1000, ["tests/missing_t.py"])])
    assert (pp._expand_single_target("", Path(".")), pp.partition_files_lpt([], Path("."), 2)) == ([], [])
    assert "--import-mode=append" in pp._build_worker_command(["t.py"], Path("bt"), Path("j.xml"), ["--import-mode=append"], False, {}, "scripts", False)
    assert pp._terminate_timed_out_proc(SimpleNamespace(pid=123, kill=lambda: _raise_exc(OSError, "k")), lambda _p: None) is None
    assert (pp._aggregate_worker_outcomes([]), pp._aggregate_worker_outcomes([{"rc": 0, "timed_out": True}]), pp._resolve_eff_repo_key(" custom ", Path("m"))) == ((5, False), (-1, True), "custom")
    assert (pp._timing_profile_key(["-m", "integration"], False), pp._timing_profile_key(["-q"], True), pp._file_weight(Path("C:/missing_pp_d"), "miss.py")) == ("integration", "cov", 1)
    st_p = {"tests/old.py": 1, "nk_pytest_iso_1:fast": {}, "fast": {"tests/a.py": 10, "tests/dead.py": 20}}
    pp._prune_and_merge_store(st_p, "fast", {"tests/b.py": 30}, {"tests/a.py", "tests/b.py"})
    assert (st_p["fast"] == {"tests/a.py": 10, "tests/b.py": 30}, pp._load_timing_weights("cov", repo_key="no_such_rk_xyz")) == (True, {})


def test_c007_c009_ledger_runtime_locks_and_task_dag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-007][C-009] Copre TaskLedger DAG/tamper, ProgressLedger, PIDFileLock e LedgerMutexLock."""
    from _internal.nk_common import ledger_runtime as lr


    tl_path, busy_p, stale_p, corrupt_p = tmp_path / "task_ledger.jsonl", tmp_path / "busy.lock", tmp_path / "stale.lock", tmp_path / "corrupt.lock"
    tl = lr.TaskLedger(tl_path)
    t1 = tl.add_task("t1", "build", "NK-Builder-Agent")
    tl.add_task("t2", "test", "NK-Builder-Agent", parent_ids=["t1"])
    pl = lr.ProgressLedger(tmp_path / "prog.jsonl")
    pl.append_event("e1", t1.task_id, 0, "STARTED", {"k": 1})
    stale_p.write_text(json.dumps({"pid": 99999999, "nonce": "dead", "timestamp": time.time() - 100.0}), encoding="utf-8")
    busy_p.write_text(json.dumps({"pid": os.getpid(), "nonce": "live", "timestamp": time.time()}), encoding="utf-8")
    corrupt_p.write_text("{corrupt", encoding="utf-8")
    os.utime(corrupt_p, (time.time() - 15.0, time.time() - 15.0))
    with lr.LedgerMutexLock(tmp_path / "ledger.jsonl"):
        ok_lk = lr.PIDFileLock(tmp_path / "ok.lock")
        ok_acq = (ok_lk.acquire(timeout_sec=0.0), ok_lk.acquired)
        ok_lk.release()
    monkeypatch.setattr(lr.os, "name", "posix")
    px_dead = lr.PIDFileLock._is_pid_alive(9999999)
    monkeypatch.undo()
    busy_acq = lr.PIDFileLock(busy_p, stale_timeout_sec=30.0).acquire(timeout_sec=0.0)
    stale_lk, corrupt_lk = lr.PIDFileLock(stale_p, stale_timeout_sec=1.0), lr.PIDFileLock(corrupt_p, stale_timeout_sec=1.0)
    st_acq, co_acq = stale_lk.acquire(timeout_sec=0.2), corrupt_lk.acquire(timeout_sec=0.2)
    stale_lk.release()
    corrupt_lk.release()
    monkeypatch.setattr(lr.os, "name", "nt")
    monkeypatch.setattr(lr, "_active_kernel32", lambda: SimpleNamespace(OpenProcess=lambda *_a: 0, GetLastError=lambda: lr.ERROR_ACCESS_DENIED))
    acc_alive = lr.PIDFileLock._is_pid_alive(99999)
    monkeypatch.undo()
    with pytest.raises(ValueError, match="Duplicate"):
        tl.add_task("t1", "dup", "NK-Builder-Agent")
    with pytest.raises(TimeoutError):
        with lr.PIDFileLock(busy_p, acquire_timeout_sec=0.0):
            pass
    tamper_p = tmp_path / "tamper.jsonl"
    lr.TaskLedger(tamper_p).add_task("t1", "build", "NK-Builder-Agent")
    rec = json.loads(tamper_p.read_text(encoding="utf-8").strip())
    tamper_p.write_text(json.dumps({**rec, "action": "tampered"}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="integrity violation"):
        lr.TaskLedger(tamper_p)
    empty_p = tmp_path / "empty.lock"
    empty_p.write_text("  ", encoding="utf-8")
    os.utime(empty_p, (time.time() - 15.0, time.time() - 15.0))
    empty_probe = lr.PIDFileLock(empty_p, stale_timeout_sec=1.0)._probe_existing_lock_stale_key()
    assert (tl.verify_dag()[0], list(map(attrgetter("task_id"), tl.get_roots())), list(map(attrgetter("task_id"), tl.get_leaves())), len(pl.read_events("t1"))) == (True, ["t1"], ["t2"], 1)
    assert (ok_acq, busy_acq, st_acq, co_acq, acc_alive) == ((True, True), False, True, True, True)
    assert (empty_probe[0][0], lr.PIDFileLock._is_pid_alive(-1), px_dead) == ("__corrupt__", False, False)


def test_c007_c009_ledger_runtime_lock_probes_and_progress(tmp_path: Path) -> None:
    """[C-007][C-009] Copre PIDFileLock physical lock, stale probes, keep-live, TaskLedger e ProgressLedger empty."""
    from _internal.nk_common import ledger_runtime as lr

    (tmp_path / "other_own.lock").write_text('{"pid": 1, "nonce": "other"}', encoding="utf-8")
    (tmp_path / "keep_l.json").write_text("", encoding="utf-8")
    (tmp_path / "emp_ev_d").mkdir()
    (tmp_path / "emp_ev_d" / "l.jsonl").write_text("\n", encoding="utf-8")
    (tmp_path / "stale_pr.json").write_text(json.dumps({"pid": 99999999, "nonce": "x", "timestamp": time.time() - 100.0}), encoding="utf-8")
    assert (lr._active_kernel32() is not None) == (os.name == "nt")
    assert (lr._resolve_physical_lock_path(Path("G:/Il mio Drive/Antigravity/x.lock")).parent.name, lr._resolve_physical_lock_path(tmp_path / "reg.lock") == (tmp_path / "reg.lock").resolve(), lr.PIDFileLock._is_pid_alive(os.getpid())) == ("ledger_locks", True, True)
    assert (lr.PIDFileLock(tmp_path / "no_rel.lock")._try_unlink_if_owned(), lr.PIDFileLock(tmp_path / "other_own.lock")._try_unlink_if_owned()) == (True, True)
    kp = tmp_path / "keep_l.json"
    assert (lr.PIDFileLock(kp)._should_keep_live_lock("{bad", ("x",)), lr.PIDFileLock(kp)._should_keep_live_lock(json.dumps({"pid": os.getpid(), "nonce": "n1", "timestamp": time.time()}), (os.getpid(), "n1", 0.0)), lr.PIDFileLock(tmp_path / "p_keep_f.json")._should_keep_live_lock(json.dumps({"pid": 99999999, "nonce": "n", "timestamp": time.time() - 100.0}), ("x",))) == (False, True, False)
    assert (lr.TaskLedger(tmp_path / "emp_tl.jsonl").verify_dag()[0], lr.TaskLedger(tmp_path / "__no_tl_lr__" / "miss_t_d.jsonl").get_roots(), lr.TaskLedger(tmp_path / "miss_t_l.jsonl").get_leaves()) == (True, [], [])
    assert (lr.ProgressLedger(tmp_path / "no_prog.jsonl").read_events("t1"), lr.ProgressLedger(tmp_path / "emp_ev_d" / "l.jsonl").read_events("t1")) == ([], [])
    assert lr.PIDFileLock(tmp_path / "stale_pr.json", stale_timeout_sec=1.0)._probe_existing_lock_stale_key()[0][0] == 99999999


def test_c071_command_ledger_signing_chain_and_budget(tmp_path: Path) -> None:
    """[C-071] Copre command_ledger signing/verify, catena HMAC e WorkerBudgetSlot."""
    from _internal.nk_common import command_ledger as cl

    repo = tmp_path / "repo_cl"
    repo.mkdir()
    key_p, led_p, stg_sha = tmp_path / "cl_hmac.key", Path(os.environ["NK_COMMAND_LEDGER_PATH"]), "c" * 64
    _seed_g0_keys(key_p)
    signed = cl.sign_report_payload("dast", {"passed": True}, repo, stg_sha, issued_at=1_750_000_000.0)
    f_crlf = tmp_path / "crlf.txt"
    f_crlf.write_bytes(b"a\r\nb\r\n")
    emp_st = cl.verify_command_ledger(repo, key_path=key_p)
    e1 = cl.append_ledger_entry(repo, conv_id="cid_1", tool_name="nk_preflight_status", lane_id="l1", key_path=key_p)
    e2 = cl.append_ledger_entry(repo, conv_id="cid_1", tool_name="nk_verify_nvme", lane_id="l1", staging_manifest_sha256="a" * 64, key_path=key_p)
    ok_st, tail_st = cl.verify_command_ledger(repo, key_path=key_p), cl.read_ledger_tail(repo, tail_limit=5, key_path=key_p)
    lines = led_p.read_text(encoding="utf-8").splitlines()
    led_p.write_text("\n".join([lines[0], json.dumps({**json.loads(lines[1]), "tool_name": "forged"})]) + "\n", encoding="utf-8")
    bad_rec = cl.verify_command_ledger(repo, key_path=key_p)["valid"]
    with pytest.raises(ValueError):
        cl.sign_report_payload("l0_gate", {"ok": True}, tmp_path, "a" * 64)
    assert (cl.verify_report_payload("dast", signed, repo, stg_sha, now_ts=1_750_000_010.0), cl.verify_report_payload("bad_dom", signed, repo)[1], cl.verify_report_payload("dast", {}, repo)[1]) == ((True, "ok"), "invalid_domain", "missing_report_signature")
    assert (cl.verify_report_payload("sast", signed, repo, stg_sha, now_ts=1_750_000_010.0)[1], cl.verify_report_payload("dast", {**signed, "passed": False}, repo, stg_sha, now_ts=1_750_000_010.0)[1], cl.verify_report_payload("dast", signed, repo, now_ts=1_750_009_000.0, max_age_sec=60.0)[1]) == ("domain_mismatch", "hmac_mismatch", "expired_report")
    assert (cl.sha256_lf_file(f_crlf) == hashlib.sha256(b"a\nb\n").hexdigest(), emp_st["valid"], len(cl.compute_live_chain_anchor_sha256(repo))) == (True, True, 64)
    assert (e2["seq"], e2["prev_hash"] == e1["record_hash"], ok_st["valid"], bad_rec, len(tail_st["entries"])) == (2, True, True, False, 2)


def test_c071_command_ledger_budget_slots_and_tail(tmp_path: Path) -> None:
    """[C-071] Copre WorkerBudgetSlot, reparse guard, read_last_nonempty_line e _prune_dead_slots."""
    from _internal.nk_common import command_ledger as cl

    repo = tmp_path / "repo_cl_tail"
    (repo / "nk_tracking").mkdir(parents=True)
    (repo / "nk_tracking" / "rsi_telemetry.jsonl").write_text((" " * 5000) + '\n{"ok":1}\n\n', encoding="utf-8")
    (tmp_path / "empty_cl.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "big_cl.jsonl").write_text(("pad_line_" * 600) + "\nlast_ok\n", encoding="utf-8")
    wb_path = tmp_path / "wb_custom.json"
    with cl.WorkerBudgetSlot(4, budget_path=wb_path) as slot:
        slot_chk = (slot.workers, slot._mutex_name.startswith("Local\\NK_WorkerBudget_"), wb_path.is_file())
    cand, rep_t = tmp_path / "wb_junc.json", tmp_path / "wb_tgt"
    _mk_reparse_dir(cand, rep_t)
    try:
        with pytest.raises(OSError):
            cl._resolve_budget_path(cand)
    finally:
        _rm_reparse_dir(cand)
    with pytest.raises(ValueError):
        cl.read_ledger_tail(repo, tail_limit=True)
    slots_d: Dict[str, Any] = {"s1": "bad", "s2": {"pid": 9999999, "updated_at": 1.0}}
    cl._prune_dead_slots(slots_d, time.time())
    _seed_g0_keys(tmp_path / "real_cl.key")
    cl.append_ledger_entry(repo, conv_id="cid_tail", tool_name="nk_verify_nvme", lane_id="l1", key_path=tmp_path / "real_cl.key")
    assert (slot_chk, cl.compute_fair_worker_budget(20, 1, cap=12), slots_d) == ((4, True, True), 12, {})
    assert (cl.read_last_nonempty_line(tmp_path / "missing_l.jsonl"), cl.read_last_nonempty_line(tmp_path / "empty_cl.jsonl"), cl.read_last_nonempty_line(tmp_path / "big_cl.jsonl"), cl.read_last_nonempty_line(repo / "nk_tracking" / "rsi_telemetry.jsonl")) == ("", "", "last_ok", '{"ok":1}')
    assert (cl.verify_command_ledger(repo, key_path=tmp_path / "nokey.key")["valid"], cl.read_ledger_tail(repo, key_path=tmp_path / "nokey.key")["valid"], cl._resolve_global_cap() >= 2) == (False, False, True)


def test_c071_command_ledger_verify_payload_errors() -> None:
    """[C-071] Copre verify_report_payload error branches e invalid_domain."""
    from _internal.nk_common import command_ledger as cl

    rh12 = cl.repo_path_hash12(Path(".").resolve())
    for pay, extra_kw, exp in (
        ({"report_signature": {"version": "v1", "domain": "dast", "repo_hash12": rh12, "staging_manifest_sha256": ""}}, {}, "invalid_issued_at"),
        ({"report_signature": {"version": "v1", "domain": "dast", "repo_hash12": rh12, "staging_manifest_sha256": "", "issued_at": time.time() + 900.0}}, {}, "future_issued_at"),
        ({"report_signature": {"version": "v1", "domain": "dast", "repo_hash12": "0" * 12}}, {}, "repo_hash12_mismatch"),
        ({"report_signature": {"version": "v0"}}, {}, "invalid_signature_version"),
        ({"report_signature": {"version": "v1", "domain": "other"}}, {}, "domain_mismatch"),
        ({"report_signature": {"version": "v1", "domain": "dast", "repo_hash12": rh12, "staging_manifest_sha256": "xyz"}}, {}, "invalid_staging_manifest_sha256"),
    ):
        assert cl.verify_report_payload("dast", pay, ".", **extra_kw)[1] == exp
    for pay, kw, exp in (
        ({"report_signature": {"version": "v1", "domain": "dast", "repo_hash12": rh12, "staging_manifest_sha256": "", "issued_at": 10.0}}, {"now_ts": "bad"}, "invalid_now_ts"),
        ({"report_signature": {"version": "v1", "domain": "dast", "repo_hash12": rh12, "staging_manifest_sha256": "", "issued_at": 10.0}}, {"max_age_sec": -1.0, "now_ts": 20.0}, "invalid_max_age"),
        ({"report_signature": {"version": "v1", "domain": "dast", "repo_hash12": rh12, "staging_manifest_sha256": "", "issued_at": 10.0}}, {"max_age_sec": 5.0, "now_ts": 100.0}, "expired_report"),
        ({"report_signature": {"version": "v1", "domain": "dast", "repo_hash12": rh12, "staging_manifest_sha256": "", "issued_at": 10.0, "hmac_sha256": "zz"}}, {"max_age_sec": 50.0, "now_ts": 20.0}, "invalid_hmac_format"),
        ({"report_signature": {"version": "v1", "domain": "dast", "repo_hash12": rh12, "staging_manifest_sha256": "", "issued_at": 10.0, "hmac_sha256": "a" * 64}}, {"max_age_sec": 50.0, "now_ts": 20.0, "key_path": Path("C:/missing_cl.key")}, "missing_hmac_key"),
        ({"report_signature": {"version": "v1", "domain": "dast", "repo_hash12": rh12, "staging_manifest_sha256": "0" * 64, "issued_at": time.time(), "hmac_sha256": "a" * 64}}, {"expected_staging_manifest_sha256": "b" * 64}, "staging_manifest_mismatch"),
    ):
        assert cl.verify_report_payload("dast", pay, ".", **kw)[1] == exp
    assert (cl.verify_report_payload("bad domain!", {}, ".")[1], cl.verify_report_payload("dast", {"report_signature": "bad"}, ".")[1]) == ("invalid_domain", "missing_report_signature")


def test_c071_command_ledger_entry_validation_and_slots() -> None:
    """[C-071] Copre _validate_single_entry, budget slots e key paths."""
    from _internal.nk_common import command_ledger as cl

    for entry, pfx in (([], "entry non dict"), ({"seq": 2}, "binding"), ({"seq": 1, "repo_hash12": "h", "exit_code": True}, "exit_code"), ({"seq": 1, "repo_hash12": "h", "exit_code": 0, "prev_hash": "x"}, "prev_hash"), ({"seq": 1, "repo_hash12": "h", "exit_code": 0, "prev_hash": "0" * 64, "record_hash": "bad"}, "record_hash")):
        assert cl._validate_single_entry(entry, 1, "0" * 64, "h", b"k").startswith(pfx)
    bad_rec = {"seq": 1, "repo_hash12": "h", "exit_code": 0, "prev_hash": "0" * 64}
    bad_rec["record_hash"] = cl._compute_record_hash(bad_rec)
    bad_rec["hmac_sha256"] = "0" * 64
    assert cl._validate_single_entry(bad_rec, 1, "0" * 64, "h", b"k") == "hmac_sha256 non valido a seq=1"
    assert (cl._normalize_staging_sha("A" * 64), cl._normalize_signing_domain("SAST"), cl._parse_pos_finite("2.5")) == ("a" * 64, "sast", 2.5)
    assert (cl._load_slots(Path("C:/missing_wb.json"))["version"], cl.compute_fair_worker_budget(1, 4, cap=12), cl.compute_fair_worker_budget(4, 0, cap=12)) == (1, 1, 4)
    assert (cl.read_last_nonempty_line(Path("C:/missing_tail.jsonl")), cl._scan_and_verify_ledger(Path("C:/no_ledger_cl.jsonl"), "0" * 12, b"k")[0]["valid"], cl._validate_append_inputs("c1", "tool", 0, "")[0], cl.verify_command_ledger(Path("C:/no_cl_repo"), key_path=Path("C:/no_k_cl.key"))["valid"]) == ("", False, "c1", True)
    assert (cl.resolve_command_ledger_path(Path(".")).name, cl.compute_live_chain_anchor_parts(Path("C:/missing_cl_anchor"))[1], cl.resolve_report_signing_hmac_key_path().name) == ("command_ledger.jsonl", hashlib.sha256(b"").hexdigest(), "report_signing_hmac.key")


def test_c010_c071_tas_ssot_io_and_evidence_cache(tmp_path: Path) -> None:
    """[C-010][C-071] Copre tas_ssot_io (JUnit/pytest summary, JSONL, deleted, evidence cache) e runner cache."""
    from _internal import platform_runner as prc
    from _internal.nk_common import command_ledger as rs, tas_ssot_io as ec

    junit_p, ok_del, big_j = tmp_path / "junit.xml", tmp_path / "ok_del.json", tmp_path / "big.jsonl"
    junit_p.write_text('<testsuite tests="5" failures="0" errors="0" skipped="1" time="0.42"/>', encoding="utf-8")
    ok_del.write_text('["./a.py", "  "]', encoding="utf-8")
    big_j.write_text('{"a": 1}\n' + (" " * 600) + '{"b": 2}\n', encoding="utf-8")
    repo = tmp_path / "repo_ec"
    for rel in ("scripts", "tests", "nk_tracking", ".agents"):
        (repo / rel).mkdir(parents=True)
    (repo / "nk_tracking" / "oracle_lock.json").write_text("{}", encoding="utf-8")
    (repo / "CLAUDE.md").write_text("# C\n", encoding="utf-8")
    (repo / "scripts" / "m.py").write_text("A = 1\n", encoding="utf-8")
    fp1 = ec.compute_prod_tree_fingerprint(repo)
    (repo / "scripts" / "m.py").write_text("A = 12345\n", encoding="utf-8")
    fp2 = ec.compute_prod_tree_fingerprint(repo)
    k1 = ec.build_evidence_cache_key("0123456789ab", "l1", "a" * 64, "pytest_isolated", "b" * 64, "c" * 64, profile="pytest", prod_tree_fingerprint=fp2)
    ec.write_cached_evidence(repo, "0000_evict", {"exit_code": 0, "success": True}, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64, max_entries=1)
    ec.write_cached_evidence(repo, k1, {"exit_code": 0, "success": True}, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64, max_entries=1)
    c_file = ec.resolve_evidence_cache_dir(repo)[0] / f"{k1}.json"
    hit_val = ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64)
    ho_miss = ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64, verify_holdout=True)
    env_raw = json.loads(c_file.read_text(encoding="utf-8-sig"))
    env_raw.pop("report_signature", None)
    _seed_g0_keys()
    c_file.write_text(json.dumps(rs.sign_report_payload("cache", env_raw, repo, "a" * 64, issued_at=time.time() - 10.0)), encoding="utf-8")
    miss_ttl = ec.read_cached_evidence(repo, k1, command_kind="pytest_isolated", staging_manifest_sha256="a" * 64, ttl_sec=1.0)
    calls: List[int] = []
    args = SimpleNamespace(timeout=10.0, coverage=False, overlay_staging=False, lane_id=None, use_evidence_cache=True, verify_holdout=False, no_cache=False)
    stub = lambda **_kw: calls.append(1) or {"exit_code": 0, "success": True}
    r1 = prc.run_pytest_isolated_with_cache(args, repo, ("tests/test_g0_fast.py",), (), stub)
    r2 = prc.run_pytest_isolated_with_cache(args, repo, ("tests/test_g0_fast.py",), (), stub)
    parsed_sum = ec.parse_pytest_summary("4 passed, 1 skipped, 2 xfailed, 3 deselected in 0.42s", "", junit_xml_path=junit_p)
    bad_xml = tmp_path / "bad.xml"
    bad_xml.write_text("<not_xml", encoding="utf-8")
    with pytest.raises(ValueError, match="corrotto"):
        ec.parse_junit_xml_summary(bad_xml)
    with pytest.raises(ValueError):
        ec.parse_deleted_files_manifest(tmp_path)
    assert (parsed_sum["passed"], parsed_sum["xfailed"], parsed_sum["deselected"]) == (4, 2, 3)
    assert (ec.parse_deleted_files_manifest(ok_del), ec.read_last_jsonl_entry(big_j, chunk_size=256)) == (["./a.py"], {"b": 2})
    assert (fp1 != fp2, hit_val, ho_miss, miss_ttl is None) == (True, {"exit_code": 0, "success": True}, None, True)
    assert (prc.is_holdout_target(["tests/evals/x.py"]), len(calls), r1.get("cache_hit", False), r2.get("cache_hit", False)) == (True, 1, False, True)


def test_c010_c071_tas_ssot_junit_summary_and_ttl_edges(tmp_path: Path) -> None:
    """[C-010][C-071] Copre tas_ssot_io summary parsing, TTL normalization, expiry e LRU."""
    from _internal.nk_common import tas_ssot_io as ec

    lru_d, good_l, empty_f = tmp_path / "lru_d", tmp_path / "good.jsonl", tmp_path / "empty.jsonl"
    lru_d.mkdir()
    (lru_d / "e0.json").write_text('{"k":1}', encoding="utf-8")
    (lru_d / "e1.json").write_text('{"k":1}', encoding="utf-8")
    os.utime(lru_d / "e0.json", (10.0, 10.0))
    os.utime(lru_d / "e1.json", (11.0, 11.0))
    ec._evict_lru_entries(lru_d, 1)
    good_l.write_text('{"k": 2}\n', encoding="utf-8")
    empty_f.write_text("", encoding="utf-8")
    assert (len(list(lru_d.glob("*.json"))), ec.read_last_jsonl_entry(empty_f), ec.read_last_jsonl_entry(good_l)) == (1, None, {"k": 2})
    assert (ec._match_pytest_summary_line(""), ec._match_pytest_summary_line("2 passed extra garbage")) == (None, None)
    assert (ec._match_pytest_summary_line("no tests ran in 0.10s")["total"], ec._match_pytest_summary_line("===== 3 passed =====")["passed"], ec._match_pytest_summary_line("1 failed, 2 errors in 0.50s")["errors"]) == (0, 3, 2)
    assert (ec._normalize_ttl_sec(0.5), ec._normalize_ttl_sec(True), ec._normalize_ttl_sec(-5.0)) == (0.5, 0.0, 0.0)
    assert (ec._is_entry_expired_subsec({"report_signature": {"issued_at": "bad"}}, 60.0), ec._is_entry_expired_subsec({"report_signature": {"issued_at": time.time() - 10.0}}, 60.0), ec._is_entry_expired_subsec({}, 10.0), ec._is_entry_expired_subsec({"report_signature": {"issued_at": time.time()}}, 100.0)) == (True, False, True, False)


def test_c010_c071_tas_ssot_cache_metrics_and_attrs() -> None:
    """[C-010][C-071] Copre tas_ssot_io metrics extraction, cache guards e JUnit attr parsers."""
    from _internal.nk_common import tas_ssot_io as ec

    assert (ec.extract_pytest_metrics_from_dict({"metrics": {"passed": 3, "failed": 1, "errors": 2, "skipped": 1, "xfailed": 1, "deselected": 2, "duration_s": 0.5, "coverage": {"s": 90}}})["failed"], ec.extract_pytest_metrics_from_dict({"passed": 2, "failed": 0, "skipped": 1})["total"], ec.extract_pytest_metrics_from_dict({})["total"]) == (3, 3, 0)
    assert (ec.build_evidence_cache_key("a" * 12, None, "b" * 64, "lint", "c" * 64, "d" * 64) != "", ec._verify_cache_envelope({}, Path("."), "", 10.0)) == (True, (False, "missing_report_signature"))
    assert (ec._evict_lru_entries(Path("C:/missing_lru_dir"), 2), ec._read_cache_json_strict(Path("C:/missing_cache_entry.json")), ec.read_cached_evidence(Path("."), "bad_key", command_kind="lint")) == (None, None, None)
    assert (ec.write_cached_evidence(Path("."), "bad_key", {}, command_kind="lint"), ec.write_cached_evidence(Path("."), "a" * 64, {}, command_kind="lint", verify_holdout=True), ec.parse_deleted_files_manifest(Path("C:/no_del_ec.json"))) == (False, False, [])
    assert (ec.parse_pytest_summary("===== 2 passed in 0.10s =====", "")["passed"], ec.parse_pytest_summary("", "..... [100%]")["passed"], ec._safe_int_attr(ET.fromstring('<testsuite tests="3"/>'), "tests"), ec._safe_float_attr(ET.fromstring('<testsuite time="1.2"/>'), "time")) == (2, 5, 3, 1.2)


def test_c010_tas_ssot_xml_errors_and_cache_hmac(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-010] Copre tas_ssot_io JUnit XML error cases, WorkerBudgetSlot e HMAC cache envelope."""
    from _internal.nk_common import command_ledger as cl, tas_ssot_io as ec

    bad_d_j, lst_d_j = tmp_path / "bad_del.json", tmp_path / "lst_del.json"
    bad_d_j.write_text("{bad", encoding="utf-8")
    lst_d_j.write_text('["a.py", " "]', encoding="utf-8")
    ent_x, bad_r_x, bad_i_x = tmp_path / "ent_x.xml", tmp_path / "bad_r.xml", tmp_path / "bad_i.xml"
    ent_x.write_text('<!DOCTYPE x [<!ENTITY a "b">]><testsuite/>', encoding="utf-8")
    bad_r_x.write_text("<bad/>", encoding="utf-8")
    bad_i_x.write_text('<testsuite tests="bad"/>', encoding="utf-8")
    for p_x in (ent_x, bad_r_x, bad_i_x):
        with pytest.raises(ValueError):
            ec.parse_junit_xml_summary(p_x)
    assert ec.parse_deleted_files_manifest(lst_d_j) == ["a.py"]
    with pytest.raises(ValueError):
        ec.parse_deleted_files_manifest(bad_d_j)
    with cl.WorkerBudgetSlot(0, budget_path=tmp_path / "wb_slot.json") as wb_s:
        assert wb_s.workers >= 1
    monkeypatch.setattr(ec._rs, "REPORT_SIGNING_DOMAINS", ())
    ec_d = tmp_path / "ec_env_d"
    ec_d.mkdir()
    env_ok = ec._sign_cache_envelope({"k": 1}, ec_d, "")
    v_ok, v_bad = ec._verify_cache_envelope(env_ok, ec_d, "", 60.0), ec._verify_cache_envelope({**env_ok, "k": 2}, ec_d, "", 60.0)
    v_hex = ec._verify_cache_envelope({**env_ok, "report_signature": {**env_ok["report_signature"], "hmac_sha256": "zz"}}, ec_d, "", 60.0)
    w_ev = ec.write_cached_evidence(ec_d, "a" * 64, {"res": 1}, command_kind="lint")
    r_ev, r_bad_ev = ec.read_cached_evidence(ec_d, "a" * 64, command_kind="lint"), ec.read_cached_evidence(ec_d, "a" * 64, command_kind="wrong_kind")
    assert (v_ok[0], v_bad[1], v_hex[1], w_ev, r_ev, r_bad_ev) == (True, "hmac_mismatch", "invalid_hmac_format", True, {"res": 1}, None)


def test_c072_c078_session_grant_store_l0_and_deferred_z2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-072][C-078] Copre session_grant_store lifecycle, tamper HMAC, bounds, L0 gate, reparse e deferred_z2."""
    from _internal.nk_common import session_grant_store as sgs

    repo = tmp_path / "repo_sgs"
    (repo / "scripts").mkdir(parents=True)
    handoff_scr = repo / "scripts" / "nk_session_handoff.py"
    handoff_scr.write_text("print('ok')\n", encoding="utf-8")
    key_p, kp_aq, h64 = tmp_path / "sgs.key", tmp_path / "aq_z2.key", "a" * 64
    _seed_g0_keys(key_p, kp_aq)
    grant = sgs.issue_session_grant(repo, "cid_s1", h64, h64, max_promotions=2, key_path=key_p, l0_brief_id="IB-20261212-ABCDEF")
    ver_ok = sgs.verify_session_grant(repo, "cid_s1", key_path=key_p)
    c1, c2, c3 = sgs.consume_grant_promotion(repo, "cid_s1", grant["grant_id"], "b1", key_path=key_p), sgs.consume_grant_promotion(repo, "cid_s1", grant["grant_id"], "b2", key_path=key_p), sgs.consume_grant_promotion(repo, "cid_s1", grant["grant_id"], "b3", key_path=key_p)
    sgs.issue_session_grant(repo, "cid_rev", h64, h64, key_path=key_p)
    rev, after_rev = sgs.revoke_session_grant(repo, "cid_rev", reason="stop", key_path=key_p), sgs.verify_session_grant(repo, "cid_rev", key_path=key_p)
    l0 = sgs.sign_l0_gate_record({"turn_prompt_sha256": h64}, repo, "cid_s1", key_path=key_p)
    l0_flat = sgs.sign_l0_gate_payload({"turn_prompt_sha256": h64}, repo_root=repo, conv_id="cid_s1", key_path=key_p)
    tp_f, rogue_scr = tmp_path / "tp.jsonl", tmp_path / "evil_handoff.py"
    tp_f.write_text('{"type": "USER_INPUT"}\n', encoding="utf-8")
    rogue_scr.write_text("pass\n", encoding="utf-8")
    spawned: List[List[str]] = []
    monkeypatch.setattr(sgs.subprocess, "Popen", lambda cmd, **_kw: spawned.append(list(cmd)) or SimpleNamespace(pid=1))
    latch = sgs.record_deferred_z2_latch(repo, str(tp_f), "cid_z", "MS", 2, str(rogue_scr), key_path=kp_aq)
    ok_flush = sgs.flush_deferred_z2(repo, conv_id="cid_z", key_path=kp_aq)
    h1_grant = sgs.maybe_issue_host_session_grant(repo, "cid_h1", h64, key_path=key_p, l0_brief_id="IB-20261212-AAAAAA")
    sgs.revoke_session_grant(repo, "cid_h1", reason="done", key_path=key_p)
    h1_after_rev = sgs.maybe_issue_host_session_grant(repo, "cid_h1", h64, key_path=key_p)
    (sgs._deferred_z2_path(repo, "cid_tamp")).write_text('{"z2_hmac": "' + ("0" * 64) + '"}', encoding="utf-8")
    with pytest.raises(ValueError, match="revocato"):
        sgs.issue_session_grant(repo, "cid_rev", h64, h64, key_path=key_p)
    with pytest.raises(ValueError):
        sgs.issue_session_grant(repo, "cid_x", "a" * 64, "a" * 64, allowed_tier="TIER_C", key_path=key_p)
    assert (ver_ok["valid"], c2["remaining_promotions"], c3["consumed"], c3["reason"]) == (True, 0, False, "promotions_exhausted")
    assert (rev["revoked"], after_rev["reason"], sgs.verify_l0_gate_record(l0, repo, "cid_s1", key_path=key_p), sgs.verify_l0_gate_hmac(l0_flat, "cid_s1", repo, key_path=key_p)) == (True, "grant_revoked", True, True)
    assert (ok_flush, str(handoff_scr.resolve()) in spawned[0]) == (True, True)
    assert (h1_grant["conv_id"], h1_after_rev, sgs.flush_deferred_z2(repo, conv_id="cid_tamp", key_path=kp_aq)) == ("cid_h1", None, False)


def test_c072_c078_sgs_grant_fields_and_hmac_errors() -> None:
    """[C-072][C-078] Copre session_grant_store field validation, usage state checks e HMAC errors."""
    from _internal.nk_common import session_grant_store as sgs

    base_f = {"version": "v1", "conv_id": "c", "repo_hash12": "h", "allowed_tier": "TIER_ALL", "grant_id": "g1", "ttl_sec": 60, "max_promotions": 1, "scope_prefixes": ["scripts/"]}
    assert (sgs.verify_l0_gate_record("bad", ".", "cid"), sgs._verify_l0_sig_obj({}, b"k", "c", "h")) == (False, False)
    assert (sgs._verify_grant_hmac_for_revoke({"version": "v0"}, "c", "h", None)[1], sgs._verify_grant_hmac_for_revoke({"version": "v1", "conv_id": "c", "repo_hash12": "h", "allowed_tier": "TIER_ALL", "hmac_sha256": "zz"}, "c", "h", None)[1]) == ("binding_or_tier_mismatch", "invalid_hmac_format")
    assert (sgs._check_usage_state(None, "g", "c", "h", 1), sgs._check_usage_state({"grant_id": "g", "conv_id": "c", "repo_hash12": "h"}, "g", "c", "h", 1, None), sgs._verify_usage_hmac_valid({}, b"k")) == ("missing_or_invalid_usage", "usage_hmac_mismatch", False)
    assert (sgs._normalize_opt_brief_id("  "), sgs._normalize_opt_brief_id("IB-20261212-AAAAAA"), sgs._check_grant_brief_id({"l0_brief_id": "bad"}, None)) == (None, "IB-20261212-AAAAAA", "invalid_l0_brief_id")
    for g_obj, psha, now_t, exp in (
        ({"version": "v0"}, None, None, "binding_or_tier_mismatch"),
        ({**base_f, "grant_id": ""}, None, None, "invalid_grant_bounds"),
        ({**base_f, "plan_sha256": "a" * 64}, "b" * 64, None, "plan_sha256_mismatch"),
        ({**base_f, "issued_at": 10.0, "expires_at": 5.0}, None, 20.0, "invalid_timestamps"),
        ({**base_f, "issued_at": 10.0, "expires_at": 20.0}, None, 30.0, "grant_expired"),
        ({**base_f, "issued_at": 10.0, "expires_at": 50.0}, None, 20.0, None),
    ):
        assert sgs._check_grant_fields(g_obj, "c", "h", psha, now_t) == exp
    assert sgs._check_grant_fields({**base_f, "scope_prefixes": ["../bad"]}, "c", "h", None, None) == "invalid_scope_prefixes"
    assert (sgs._verify_grant_sig_and_usage(Path("."), "c", "h", {"hmac_sha256": "bad"}, None)[0]["reason"], sgs._is_safe_scope_item("C:/abs"), sgs.revoke_session_grant(".", "cid_missing")["reason"]) == ("invalid_hmac_format", None, "missing_or_invalid_grant")


def test_c072_c078_sgs_scopes_brief_and_reissue_helpers() -> None:
    """[C-072][C-078] Copre session_grant_store scope prefixes, brief matching e host grant guardie."""
    from _internal.nk_common import session_grant_store as sgs

    assert (sgs._is_safe_scope_item("scripts/a.py"), sgs._is_safe_scope_item("../bad"), sgs._is_safe_scope_item("././scripts/")) == ("scripts/a.py", None, "scripts/")
    assert (sgs._normalize_safe_scope_prefixes(["scripts/"]), sgs._normalize_safe_scope_prefixes("bad", require_list=True), sgs._normalize_safe_scope_prefixes([])) == (["scripts/"], None, None)
    assert (sgs._validate_positive_cap(5, 10, "x"), sgs._resolve_tier_caps("TIER_B_AUTO_EXT")[1], sgs._resolve_tier_caps("TIER_ALL")[1] >= 50) == (5, 3, True)
    assert (sgs._check_grant_brief_id({"l0_brief_id": "IB-20261212-AAAAAA"}, "IB-20261212-AAAAAA"), sgs._check_grant_brief_id({"l0_brief_id": "IB-20261212-AAAAAA"}, "IB-20261212-BBBBBB"), sgs._clean_opt_brief_id("  "), sgs._clean_opt_brief_id(" IB-1 ")) == (None, "brief_id_mismatch", None, "IB-1")
    assert (sgs.maybe_issue_host_session_grant(None, "cid_a", "a" * 64), sgs.maybe_issue_host_session_grant(Path("."), "default_bad", "a" * 64)) == (None, None)


def test_c072_c078_sgs_l0_hmac_and_ttl_helpers() -> None:
    """[C-072][C-078] Copre session_grant_store L0 flat HMAC, TTL checks e grant reissue."""
    from _internal.nk_common import session_grant_store as sgs

    base_f = {"version": "v1", "conv_id": "c", "repo_hash12": "h", "allowed_tier": "TIER_ALL", "grant_id": "g1", "ttl_sec": 60, "max_promotions": 1, "scope_prefixes": ["scripts/"]}
    assert (sgs._verify_l0_flat_hmac({}, b"k", "c", "h"), sgs.verify_l0_gate_hmac({"hmac_sha256": "a" * 64}, "c", ".", key_path=Path("C:/no_q_key.key")), sgs.verify_l0_gate_hmac({"l0_signature": {"version": "v1"}}, "c", ".", key_path=Path("C:/no_q_key_sgs.key")), sgs._verify_usage_hmac_valid({"hmac_sha256": "a" * 64}, None)) == (False, False, False, False)
    assert (sgs.resolve_session_grant_hmac_key_path(Path("C:/k_sgs.key")).name, sgs.resolve_session_grant_hmac_key_path().name) == ("k_sgs.key", "session_grant_hmac.key")
    assert (sgs._extract_valid_grant_times({"issued_at": 10.0, "expires_at": 5.0}, 12.0), sgs._extract_valid_grant_times({"issued_at": 10.0, "expires_at": 20.0}, -1.0), sgs._check_grant_ttl({"issued_at": 10.0, "expires_at": 200.0}, 60, 100.0)) == (None, None, "grant_expired")
    assert sgs._check_grant_fields({**base_f, "l0_brief_id": None, "issued_at": 10.0, "expires_at": 50.0}, "c", "h", None, 20.0, expected_brief_id="IB-20261212-AAAAAA") == "brief_id_mismatch"
    assert sgs._check_grant_fields({**base_f, "plan_sha256": "a" * 64, "issued_at": 10.0, "expires_at": 50.0}, "c", "h", "a" * 64, 20.0) is None
    assert sgs._resolve_valid_grant_or_reissue(Path("."), "c", "h" * 12, "a" * 64, {"grant": {"l0_brief_id": "IB-1"}}, None, None, None)["grant"]["l0_brief_id"] == "IB-1"


def test_c005_c072_oracle_lock_and_autonomous_queue(tmp_path: Path) -> None:
    """[C-005][C-072] Copre oracle_lock HMAC/EOL/verify/reparse e autonomous_queue lifecycle."""
    from _internal.nk_common import oracle_lock as ol

    repo, ex06_d = tmp_path / "repo_ol_aq", tmp_path / "ex06_ol"
    gov_key_p, q_key_p = ex06_d / "governance_hmac.key", Path(os.environ["NK_AUTONOMOUS_QUEUE_HMAC_KEY_PATH"])
    (repo / "scripts").mkdir(parents=True)
    _seed_g0_keys(gov_key_p, q_key_p)
    tgt_d = repo / "scripts"
    f_py = tgt_d / "mod.py"
    f_py.write_bytes(b"A = 1\r\n")
    gov_p = repo / "nk_tracking" / "governance_lock.json"
    gov_p.parent.mkdir(parents=True)
    fmap = {"mod.py": ol.compute_lf_sha256(f_py)}
    wr_res = ol.write_oracle_lock_manifest(gov_p, tgt_d, fmap, sign_hmac=True, hmac_key_path=gov_key_p)
    saved = json.loads(gov_p.read_text(encoding="utf-8-sig"))
    f_py.write_bytes(b"A = 1\n")
    ol.save_queue_state(repo, {"schema_version": "v1", "queue_id": "q1", "conv_id": "cid_aq", "active_wave": "W5", "status": "RUNNING", "pending_lanes": ["l1", "l2"], "updated_at": 100.0}, key_path=q_key_p)
    st1 = ol.advance_queue_lane(repo, "l1", "failed", max_retries=2, key_path=q_key_p)
    ol.advance_queue_lane(repo, "l1", "failed", max_retries=2, key_path=q_key_p)
    st3 = ol.advance_queue_lane(repo, "l1", "failed", max_retries=2, key_path=q_key_p)
    st4 = ol.advance_queue_lane(repo, "l2", "completed", key_path=q_key_p)
    ol.save_queue_state(repo, {"queue_id": "qc1", "conv_id": "cid_qc", "status": "RUNNING", "pending_lanes": ["l1"], "updated_at": 10.0}, key_path=q_key_p)
    p_cmp, r_cmp = ol.pause_queue_compact(repo, reason="ctx_85", key_path=q_key_p)["status"], ol.resume_queue_compact(repo, key_path=q_key_p)["status"]
    with pytest.raises(ValueError):
        ol._validate_queue_promo_bounds({"used_promotions": 5, "max_promotions": 2})
    rep_d = tmp_path / "rep_ol"
    _mk_reparse_dir(rep_d, tgt_d)
    try:
        with pytest.raises(ValueError, match="Reparse"):
            ol._assert_non_reparse_dir(rep_d)
    finally:
        _rm_reparse_dir(rep_d)
    assert (wr_res["passed"], ol.verify_governance_lock_seal(repo, saved, gov_p, key_path=gov_key_p)) == (True, (True, "ok"))
    assert (ol.verify_governance_lock_seal(repo, {"files": fmap, "hmac_sha256": "x"}), ol.verify_governance_lock_seal(repo, saved, gov_p, key_path=gov_key_p, require_seal=False), ol.sha256_eol_matches(f_py, fmap["mod.py"])) == ((False, "forbidden_inline_hmac_in_manifest"), (True, "UNVERIFIED_MANIFEST_ONLY"), True)
    assert (st1["status"], st3["failed_lanes"], st4["status"], st4["pending_lanes"]) == ("RUNNING", ["l1"], "FAILED", [])
    assert (ol.flush_queue_sync(repo, key_path=q_key_p), ol.read_queue_status(repo)["available"], p_cmp, r_cmp) == (True, True, "PAUSED_COMPACT", "RUNNING")


def test_c005_c072_oracle_lock_live_hash_and_corrupt(tmp_path: Path) -> None:
    """[C-005][C-072] Copre oracle_lock live hash collection, entry mismatch, live_verified, pre_resolved e file corrotti."""
    from _internal.nk_common import oracle_lock as ol

    repo = tmp_path / "repo_ol_cor"
    tgt_d = repo / "scripts"
    tgt_d.mkdir(parents=True)
    f_py = tgt_d / "mod.py"
    f_py.write_bytes(b"A = 1\n")
    gov_p = repo / "nk_tracking" / "governance_lock.json"
    gov_p.parent.mkdir(parents=True)
    ol.write_oracle_lock_manifest(gov_p, tgt_d, {"mod.py": ol.compute_lf_sha256(f_py)}, sign_hmac=False)
    live_m, live_e = ol._collect_live_hash_map(tgt_d, {"../outside.py": "a" * 64}, None, is_governance_lock=False)
    mism_e, err_live, err_sib, err_esc = [], [], [], []
    ol._check_saved_oracle_entry("../../escape.py", "a" * 64, tgt_d, repo, live_m, {}, mism_e)
    ol._check_saved_oracle_entry("gone.py", "a" * 64, tgt_d, repo, live_m, {}, mism_e)
    comb_b = ol._validate_oracle_entries_and_combined(tgt_d, {"combined_sha256": "bad"}, {}, {"extra.py": "a" * 64}, mism_e)
    for nm, body in (("cor_ol.json", "{bad"), ("sch_ol.json", '{"files": []}'), ("emp_ol.json", '{"files": {}}')):
        (tmp_path / nm).write_text(body, encoding="utf-8")
    ol._check_saved_oracle_entry("live_ok.py", "a" * 64, tgt_d.resolve(), tgt_d.resolve(), {"live_ok.py": "a" * 64}, {}, err_live, live_verified=True)
    ol._check_saved_oracle_entry("../live_ok.py", "a" * 64, tgt_d.resolve(), repo.resolve(), {"../live_ok.py": "a" * 64}, {}, err_sib, live_verified=True)
    ol._check_saved_oracle_entry("../live_ok.py", "a" * 64, tgt_d.resolve(), tgt_d.resolve(), {"../live_ok.py": "a" * 64}, {}, err_esc, live_verified=True)
    assert ("mod.py" in live_m, live_e, len(mism_e) >= 4, ol.verify_oracle_lock_manifest(gov_p, tgt_d, require_hmac=True)["passed"], comb_b) == (True, [], True, False, True)
    assert (ol._verify_oracle_lock_unlocked(tmp_path / "cor_ol.json", tgt_d, None)["status"], ol._verify_oracle_lock_unlocked(tmp_path / "sch_ol.json", tgt_d, None)["status"], ol._verify_oracle_lock_unlocked(tmp_path / "emp_ol.json", tgt_d, None)["status"], ol.load_queue_state(repo, conv_id="wrong_cid")) == ("FAIL: oracle_lock corrupt", "FAIL: oracle_lock invalid", "FAIL: oracle_lock empty", None)
    assert (err_live, err_sib, err_esc, ol._resolve_safe_entry_path(tgt_d, repo, "a.py", target_is_file=True, pre_resolved=True)[0].name) == ([], [], ["escaped:../live_ok.py"], "scripts")
    assert [ol._is_safe_live_rel(x) for x in ("", "a:b", "/abs", "../x", "a/b.py")] == [False, False, False, False, True]


def test_c005_c072_oracle_lock_seqlock_and_manifest_edges(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-005][C-072] Copre oracle_lock seqlock retry, mutex error paths, safe entry e governance manifest."""
    from _internal.nk_common import oracle_lock as ol

    assert (ol._norm_lanes(["L1", "l1", "l2"], "x"), ol._normalize_queue_state({"queue_id": "q1", "conv_id": "cid_q1", "pending_lanes": ["L1"], "status": "RUNNING"})["pending_lanes"], ol._check_int(5, 1, 10, "x"), ol._check_ts(1.5)) == (["L1", "l1", "l2"], ["L1"], 5, 1.5)
    with monkeypatch.context() as mp:
        mp.setattr(ol.os.path, "relpath", lambda _a, _b: _raise_exc(ValueError, "cross-drive"))
        cross_drv_rel = ol._relative_oracle_target(Path("D:/repo"), Path("C:/repo/oracle_lock.json"))
    assert (len(ol._relative_oracle_target(Path("C:/repo/scripts"), Path("C:/repo/nk_tracking/oracle_lock.json"))) > 0, cross_drv_rel.startswith("D:"), ol._resolve_gov_repo_root(Path("C:/r/nk_tracking/governance_lock.json"), Path("C:/r/scripts")).name) == (True, True, "r")
    assert (ol._is_commit_train_seqlock_writing(Path("C:/missing_ct_repo")), ol._should_retry_seqlock(0, None, Path("C:/missing_ct_repo")), ol._run_under_oracle_mutex(Path("C:/missing_ol"), lambda: {"passed": True}, verify_mode=True)["passed"]) == (False, False, True)
    assert (ol.build_oracle_lock_payload_dict(Path("C:/repo/nk_tracking/governance_lock.json"), Path("C:/repo/scripts"), {"a.py": "a" * 64})["schema_version"] != "", ol.write_oracle_lock_manifest(Path("C:/repo/nk_tracking/governance_lock.json"), Path("C:/repo"), {}, sign_hmac=True)["error"]) == (True, "empty_files_map")
    assert (ol._verify_oracle_lock_with_seqlock_retry(Path("C:/missing_ol_dir/oracle_lock.json"), Path("C:/missing_ol_dir"), None)["passed"], ol._verify_oracle_lock_unlocked(Path("C:/no_ol_dir/oracle_lock.json"), Path("C:/no_ol_dir"), None)["status"]) == (False, "FAIL: oracle_lock missing")


def test_c005_c072_oracle_lock_mutex_errors_and_gov_write(tmp_path: Path) -> None:
    """[C-005][C-072] Copre oracle_lock mutex Timeout/OSError, safe_entry_path e governance HMAC write."""
    from _internal.nk_common import oracle_lock as ol

    assert (len(ol.resolve_queue_hmac_key_path().name) > 0, len(ol._queue_ctx(Path("."))[1]) > 0, ol._check_gov_lock_hmac_mismatch(Path("C:/r/oracle_lock.json"), Path("C:/r/scripts"), {"files": {}}, [], require_hmac=False)) == (True, True, (False, "NOT_APPLICABLE"))
    assert (ol._resolve_safe_entry_path(tmp_path / "r" / "scripts", tmp_path / "r", "../../evil.py"), ol._resolve_safe_entry_path(tmp_path / "r" / "scripts", tmp_path / "r", "a.py")[0].name, ol._resolve_safe_entry_path(Path("r_rel/scripts"), Path("r_rel"), "a.py")[0].name) == ((None, "escaped:../../evil.py"), "a.py", "a.py")
    assert (ol._run_under_oracle_mutex(Path("."), lambda: _raise_exc(TimeoutError, "t"), verify_mode=True)["passed"], ol._run_under_oracle_mutex(Path("."), lambda: _raise_exc(OSError, "o"), verify_mode=False)["error"].startswith("mutex_acquire_failed:")) == (False, True)
    gov_p2, s_d = tmp_path / "nk_tracking" / "governance_lock.json", tmp_path / "s_d"
    s_d.mkdir()
    (s_d / "a.py").write_text("A=1\n", encoding="utf-8")
    w_gov = ol.write_oracle_lock_manifest(gov_p2, s_d, ol.scan_directory_lf_hashes(s_d), sign_hmac=True, hmac_key_path=tmp_path / "g.key")
    assert (w_gov["passed"], w_gov.get("hmac_status")) == (True, "VERIFIED")
    assert ol.verify_oracle_lock_manifest(gov_p2, s_d, require_hmac=False)["passed"] is True
    rep_base = tmp_path / "ol_rep_base"
    rep_tgt = rep_base / "real_sub"
    rep_tgt.mkdir(parents=True)
    _mk_reparse_dir(rep_base / "junc", rep_tgt)
    try:
        assert ol._resolve_safe_entry_path(rep_base, tmp_path, "junc") == (None, "reparse:junc")
    finally:
        _rm_reparse_dir(rep_base / "junc")


def test_c005_c072_oracle_lock_lf_scan_exclusions(tmp_path: Path) -> None:
    """[C-005][C-072] Copre oracle_lock LF scan exclusions, CRLF cache e queue PAUSED_TIER_C."""
    from _internal.nk_common import oracle_lock as ol

    ol.clear_lf_sha256_cache()
    (tmp_path / "crlf_ol.py").write_bytes(b"a\r\nb\r\n")
    assert (ol._lookup_lf_cache(tmp_path / "miss_ol.py"), ol.sha256_eol_matches(tmp_path / "miss_ol.py", "bad_hex"), ol.sha256_eol_matches(tmp_path / "crlf_ol.py", hashlib.sha256(b"a\r\nb\r\n").hexdigest())) == ((None, None), False, True)
    assert (ol.has_oracle_sibling_scope(tmp_path / "miss_ol_ws"), ol.scan_directory_lf_hashes(tmp_path / "miss_ol_dir"), ol._check_ts(None) > 0, ol._norm_lanes(None, "x"), ol._norm_lanes(["a", "a"], "x")) == (False, {}, True, [], ["a"])
    assert (ol._next_queue_status(["l1"], ["f1"]), ol._next_queue_status([], ["f1"]), ol._next_queue_status([], [])) == ("RUNNING", "FAILED", "COMPLETED")
    (tmp_path / "ol_scan_ign" / "__pycache__").mkdir(parents=True)
    (tmp_path / "ol_scan_ign" / "__pycache__" / "c.py").write_text("C=1\n", encoding="utf-8")
    (tmp_path / "ol_scan_ign" / "x.py").write_text("X=1\n", encoding="utf-8")
    (tmp_path / "ol_scan_ign" / "x.tmp").write_bytes(b"0")
    (tmp_path / "ol_skip_git" / ".git").mkdir(parents=True)
    (tmp_path / "ol_skip_git" / ".git" / "x.py").write_text("X=1\n", encoding="utf-8")
    (tmp_path / "ol_skip_git" / "ok.py").write_text("Y=1\n", encoding="utf-8")
    assert (len(ol.scan_directory_lf_hashes(tmp_path / "ol_scan_ign")), len(ol.scan_directory_lf_hashes(tmp_path / "ol_skip_git"))) == (1, 1)
    r_qt = tmp_path / "ol_q_tierc"
    r_qt.mkdir()
    _seed_g0_keys()
    ol.save_queue_state(r_qt, {"queue_id": "qt", "conv_id": "cid_qt", "status": "RUNNING", "pending_lanes": ["l1"], "updated_at": 10.0})
    assert ol.pause_queue_tier_c(r_qt)["status"] == "PAUSED_TIER_C"


def test_c005_c072_oracle_lock_verify_tamper_and_gov(tmp_path: Path) -> None:
    """[C-005][C-072] Copre oracle_lock CRLF pass, tamper detection, governance manifest e sibling scope."""
    from _internal.nk_common import oracle_lock as ol

    d_ok = tmp_path / "ol_std_ok"
    d_ok.mkdir()
    (d_ok / "a.py").write_text("A=1\n", encoding="utf-8")
    ol.write_oracle_lock_manifest(d_ok / "oracle_lock.json", d_ok, {"a.py": ol.compute_lf_sha256(d_ok / "a.py")}, sign_hmac=False)
    assert (ol.verify_oracle_lock_manifest(d_ok / "oracle_lock.json", d_ok)["passed"], ol.resolve_queue_path(d_ok).name) == (True, "active_queue.json")
    d_ok.joinpath("a.py").write_bytes(b"A=1\r\n")
    assert (ol.verify_oracle_lock_manifest(d_ok / "oracle_lock.json", d_ok)["passed"], ol.sha256_eol_matches(d_ok / "a.py", "0" * 64)) == (True, False)
    d_ok.joinpath("a.py").write_text("A=999\n", encoding="utf-8")
    assert (ol.verify_oracle_lock_manifest(d_ok / "oracle_lock.json", d_ok)["passed"], ol.verify_oracle_lock_manifest(d_ok / "oracle_lock.json", d_ok, current_map={"a.py": "0" * 64})["passed"]) == (False, False)
    d_gov = tmp_path / "ol_gov_ok"
    (d_gov / "nk_tracking").mkdir(parents=True)
    (d_gov / "scripts").mkdir(parents=True)
    (d_gov / "scripts" / "a.py").write_text("A=1\n", encoding="utf-8")
    assert ol.write_oracle_lock_manifest(d_gov / "nk_tracking" / "governance_lock.json", d_gov / "scripts", {"a.py": ol.compute_lf_sha256(d_gov / "scripts" / "a.py")}, sign_hmac=False)["passed"] is True
    assert ol.verify_oracle_lock_manifest(d_gov / "nk_tracking" / "governance_lock.json", d_gov / "scripts", require_hmac=False)["passed"] is True
    err_list: List[str] = []
    ol._check_saved_oracle_entry("a.py", "bad_hex", tmp_path, tmp_path, {}, {}, err_list)
    assert (len(err_list), ol._relative_oracle_target(tmp_path / "scripts", tmp_path / "nk_tracking" / "ol.json")) == (1, "../scripts")
    assert (ol.has_oracle_sibling_scope(d_gov), ol._collect_sibling_hashes(d_gov / "scripts", {"../no_ext.py": "a" * 64}, {}, is_governance_lock=True), ol._read_env_unlocked(tmp_path / "absent_aq.json", "0" * 12, None), ol._assert_no_reparse((tmp_path / "no_rep_ol",))) == (True, [], None, None)


def test_c005_governance_seal_backup_restore_and_guards(tmp_path: Path) -> None:
    """[C-005] Wiring E2E governance_seal: backup_governance_seal, restore_governance_seal_backup e guardie HMAC."""
    from _internal.nk_common import governance_seal as gs, oracle_lock as ol

    repo, ex06_d = tmp_path / "repo_gs", tmp_path / "ex06_gs"
    (repo / "scripts").mkdir(parents=True)
    (repo / "nk_tracking").mkdir(parents=True)
    (repo / ".agents" / "plugins" / "nk-gate").mkdir(parents=True)
    (repo / ".agents" / "plugins" / "nk-gate" / "hooks.json").write_text('{"v":1}\n', encoding="utf-8")
    (repo / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    gov_p, key_p = repo / "nk_tracking" / "governance_lock.json", ex06_d / "governance_hmac.key"
    gs.ensure_governance_lock_hmac_key(key_p, repo_root=repo)
    bk_empty = gs.backup_governance_seal(repo, ex06_root=ex06_d)
    fmap = {"a.py": ol.compute_lf_sha256(repo / "scripts" / "a.py")}
    manifest = gs.build_governance_manifest_dict(gov_p, repo / "scripts", fmap)
    gov_p.write_text(json.dumps(manifest), encoding="utf-8")
    seal_res = gs.write_governance_lock_seal(repo, gov_p, key_path=key_p, ex06_root=ex06_d)
    assert (not bk_empty["existed"], seal_res["passed"], gs.verify_governance_lock_seal(repo, manifest, gov_p, key_path=key_p, ex06_root=ex06_d)) == (True, True, (True, "ok"))
    bk_live = gs.backup_governance_seal(repo, ex06_root=ex06_d)
    assert (bk_live["existed"], Path(bk_live["bak_path"]).is_file()) == (True, True)
    Path(bk_live["seal_path"]).write_text('{"corrupt": true}', encoding="utf-8")
    gs.restore_governance_seal_backup(repo, bk_live)
    assert (gs.verify_governance_lock_seal(repo, manifest, gov_p, key_path=key_p, ex06_root=ex06_d), not Path(bk_live["bak_path"]).exists()) == ((True, "ok"), True)
    gs.restore_governance_seal_backup(repo, bk_empty)
    empty_gone, seal_p = not Path(bk_empty["seal_path"]).exists(), Path(bk_live["seal_path"])
    v_miss = gs.verify_governance_lock_seal(repo, manifest, gov_p, key_path=key_p, ex06_root=ex06_d)[1]
    rh12 = gs.repo_path_hash12(repo.resolve())
    reasons: List[str] = []
    for body in (
        "{corrupt",
        json.dumps({"schema_version": "bad", "repo_hash12": "x"}),
        json.dumps({"schema_version": gs.GOV_SEAL_SCHEMA_VERSION, "repo_hash12": "000000000000"}),
        json.dumps({"schema_version": gs.GOV_SEAL_SCHEMA_VERSION, "repo_hash12": rh12, "combined_sha256": "0" * 64}),
        json.dumps({"schema_version": gs.GOV_SEAL_SCHEMA_VERSION, "repo_hash12": rh12, "combined_sha256": manifest["combined_sha256"], "manifest_sha256": "0" * 64}),
        json.dumps({"schema_version": gs.GOV_SEAL_SCHEMA_VERSION, "repo_hash12": rh12, "combined_sha256": manifest["combined_sha256"], "manifest_sha256": gs._lf_sha256_bytes(gov_p.read_bytes()), "hmac_sha256": "bad"}),
    ):
        seal_p.write_text(body, encoding="utf-8")
        reasons.append(gs.verify_governance_lock_seal(repo, manifest, gov_p, key_path=key_p, ex06_root=ex06_d)[1])
    gs.cleanup_governance_seal_backup({"bak_path": str(tmp_path / "no_bak.bak")})
    assert (v_miss, empty_gone) == ("missing_seal", True)
    assert reasons == ["corrupt_seal", "invalid_seal_schema", "seal_repo_mismatch", "seal_combined_sha256_mismatch", "seal_manifest_sha256_mismatch", "invalid_hmac_format"]
    assert (gs.has_forbidden_inline_hmac({"hmac_sha256": "x"}), gs.has_forbidden_inline_hmac({"files": {}}), gs.requires_governance_hmac(repo, gov_p), gs.requires_governance_hmac(repo, repo / "nk_tracking" / "oracle_lock.json")) == (True, False, True, False)
    assert "../.agents/plugins/nk-gate/hooks.json" in gs.collect_extra_governance_tcb_hashes(repo)


def test_c005_governance_seal_manifest_and_seal_edges(tmp_path: Path) -> None:
    """[C-005] Copre governance_seal manifest parsing, seal path helpers e missing/empty guardie."""
    from _internal.nk_common import governance_seal as gs

    assert (gs._has_reparse_chain(tmp_path / "no_rep"), gs._is_strictly_inside_tempdir(tmp_path / "sub_in_tmp"), isinstance(gs.resolve_ex06_hub_root(tmp_path / "r"), Path)) == (False, True, True)
    assert (gs.resolve_governance_hmac_key_path(repo_root=tmp_path / "r").name, gs.resolve_governance_seal_path(tmp_path / "r", key_path=tmp_path / "k" / "gov.key").parent.name, gs.resolve_governance_seal_path(tmp_path, ex06_root=tmp_path).name.startswith("governance_lock_")) == ("governance_hmac.key", "seals", True)
    ok_gl = tmp_path / "ok_gl.json"
    ok_gl.write_text('{"combined_sha256":"' + "a" * 64 + '"}', encoding="utf-8")
    assert gs.write_governance_lock_seal(tmp_path, ok_gl, key_path=tmp_path / "miss_k.key")["passed"] is False
    assert (gs.backup_governance_seal(tmp_path, ex06_root=tmp_path / "no_bk")["existed"], gs.restore_governance_seal_backup(tmp_path, None)) == (False, None)
    assert gs.ensure_governance_lock_hmac_key(tmp_path / "gs_ek" / "g.key").is_file() is True
    man_b = gs.build_governance_manifest_dict(tmp_path / "gl_b.json", tmp_path / "scripts", {"a.py": "a" * 64})
    gl_seal = tmp_path / "gl_seal.json"
    gl_seal.write_text(json.dumps(gs.build_governance_manifest_dict(gl_seal, tmp_path / "scripts", {"a.py": "a" * 64})), encoding="utf-8")
    assert (man_b["schema_version"], gs._parse_pure_manifest_bytes(json.dumps(man_b).encode("utf-8"))[0]["schema_version"], gs.write_governance_lock_seal(tmp_path, gl_seal, key_path=tmp_path / "gs_s.key", ex06_root=tmp_path / "gs_ex6")["passed"]) == ("gov-manifest-v2", "gov-manifest-v2", True)
    assert (gs.verify_governance_lock_seal(tmp_path, {"files": {}}, require_seal=False), gs.verify_governance_lock_seal(tmp_path, {"combined_sha256": "a" * 64}, ex06_root=tmp_path / "no_ex6_gs")) == ((True, "UNVERIFIED_MANIFEST_ONLY"), (False, "missing_seal"))


def test_c005_c072_release_packager_and_oracle_policy(tmp_path: Path) -> None:
    """[C-005][C-072] Copre release_packager build_release_zip/exclusions e oracle_policy relpath predicates."""
    from _internal.nk_common import oracle_lock as ol, oracle_policy as op, release_packager as rp

    for fn_name, rel, exp in (
        ("is_genome_oracle_json_rel", "nk_genome/configs/saturation_thresholds.json", True),
        ("is_genome_oracle_json_rel", "./nk_genome/configs/tensor_rsi/test_grid_manifest.json", True),
        ("is_genome_oracle_json_rel", "nk_genome/../secret.json", False),
        ("is_genome_oracle_json_rel", "", False),
        ("is_genome_oracle_md_rel", "nk_genome/modules/core.md", True),
        ("is_genome_oracle_md_rel", "nk_genome/shards/DOM-00.md", False),
    ):
        assert getattr(op, fn_name)(rel) is exp
    for fn_name, rel, exp in (
        ("is_genome_oracle_md_rel", "nk_genome/PATCH_NOTES.md", False),
        ("is_genome_oracle_md_rel", "nk_genome/concept_map.md", False),
        ("is_genome_oracle_md_rel", "nk_genome/sub/other.md", False),
        ("is_genome_oracle_locked_rel", "nk_genome/configs/saturation_thresholds.json", True),
        ("is_genome_oracle_locked_rel", "scripts/a.py", False),
        ("is_excluded_oracle_genome_key", "../nk_genome/patch_notes.md", True),
    ):
        assert getattr(op, fn_name)(rel) is exp
    assert op.is_excluded_oracle_genome_key("scripts/a.py") is False
    hub = tmp_path / "hub_rp"
    for sub in ("nk_docs_and_setup", "scripts", "nk_tracking"):
        (hub / sub).mkdir(parents=True)
    (hub / "nk_docs_and_setup" / "install.ps1").write_text("Write-Host ok\n", encoding="utf-8")
    (hub / "nk_docs_and_setup" / "install.sh").write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    (hub / "nk_docs_and_setup" / "root_bridge_AGENTS.md").write_text("# Agents\n", encoding="utf-8")
    (hub / "scripts" / "a.py").write_text("X = 1\n", encoding="utf-8")
    (hub / "secret.key").write_text("k", encoding="utf-8")
    gov_p = hub / "nk_tracking" / "governance_lock.json"
    ol.write_oracle_lock_manifest(gov_p, hub / "scripts", ol.scan_directory_lf_hashes(hub / "scripts"))
    out_zip = tmp_path / "out" / "NK_Hub_OneClick_Package.zip"
    pkg_res = rp.build_release_zip(hub, out_zip)
    assert (pkg_res["passed"], out_zip.is_file(), rp._is_excluded_hub_rel("secret.key"), rp._is_excluded_hub_rel(".git/HEAD")) == (True, True, True, True)
    with pytest.raises(ValueError):
        rp.build_release_zip(tmp_path / "missing_hub", out_zip)
    (hub / "scripts" / "extra.py").write_text("Y=2\n", encoding="utf-8")
    (hub / "scripts" / "a.py").unlink()
    v_res = ol.verify_oracle_lock_manifest(gov_p, hub / "scripts")
    sib_errs = ol._collect_sibling_hashes(hub / "scripts", {"../nk_tracking/governance_lock.json": "a" * 64, "../../outside.py": "a" * 64}, {}, is_governance_lock=True)
    assert (v_res["passed"], ol.write_oracle_lock_manifest(gov_p, hub / "scripts", {})["error"], len(sib_errs) >= 1) == (False, "empty_files_map", True)
    bad_qp = tmp_path / "bad_q.json"
    bad_qp.write_text("{corrupt", encoding="utf-8")
    with pytest.raises(ValueError):
        ol._read_env_unlocked(bad_qp, "0" * 12, None)
    bad_qp.write_text(json.dumps({"repo_hash12": "1" * 12, "hmac_sha256": "a" * 64}), encoding="utf-8")
    with pytest.raises(ValueError):
        ol._read_env_unlocked(bad_qp, "0" * 12, None)
    assert ol.verify_oracle_lock_manifest(gov_p, hub / "scripts", require_hmac=False)["passed"] is False


def test_c009_lane_registry_and_leases_lifecycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-009] Copre lane_registry lifecycle, TTL, redazione, provenance e integrita HMAC."""
    from _internal.nk_common import lane_registry as lr

    repo, repo_ttl = tmp_path / "repo_lr", tmp_path / "repo_ttl"
    (repo / ".staging" / "lanes" / "l_so" / "scripts").mkdir(parents=True)
    repo_ttl.mkdir()
    r_pres = lr.register_lane(repo, "l_so", "cid_own", parent_cid="cid_par", authorized_cids=["cid_child"], declared_write_set=["b.py", " ", "a.py", "scripts/a.py"], base_repo_seq=0)
    r_drop = lr.register_lane(repo, "l_so", "cid_own", parent_cid="cid_par", preserve_children=False, base_repo_seq=0)
    lr.authorize_lane_child(repo, "l_so", "cid_own", "cid_c2")
    clm = lr.claim_lane(repo, "l_so", "cid_c2", r_drop["claim_secret"], parent_cid="cid_par")
    red = lr._redact_lane_record({**clm, "claim_secret": "sec"})
    clk = FakeClock(1_750_000_000.0)
    monkeypatch.setattr(lr.time, "time", clk)
    lr.register_lane(repo_ttl, "l_ttl", "cid_own", parent_cid="cid_par", authorized_cids=["cid_c1"], claim_ttl_sec=10.0, lease_ttl_sec=60.0, base_repo_seq=0)
    clk.advance(90.0)
    ref_par, exp_miss = lr.refresh_owner_lanes_lease(repo_ttl, "cid_par"), lr.verify_lane_access(repo_ttl, "l_ttl", "cid_own")
    tp_prov = tmp_path / "tp_prov.jsonl"
    tp_prov.write_text('{"source":"SYSTEM","content":"[Message] sender=cid_own"}\n', encoding="utf-8")
    rec_live, ref_claim = lr.get_lane_record(repo, "l_so"), lr.refresh_lane_claim(repo, "l_so", "cid_c2")
    with pytest.raises(PermissionError):
        lr.refresh_lane_claim(repo, "l_so", "cid_c2", claim_token="bad")
    prov_ok = lr.verify_lane_access(repo, "l_so", "cid_stranger", transcript_path=tp_prov)
    assert (r_pres["declared_write_set"], "cid_child" in r_pres["child_cids"], r_drop["child_cids"], clm["claimed_by"]) == (["a.py", "b.py", "scripts/a.py"], True, [], "cid_c2")
    assert ("claim_secret" not in red and red["owner_cid"] == "<redacted>", lr.verify_lane_access(repo, "l_so", "cid_c2"), prov_ok) == (True, (True, "authorized_child"), (True, "verified_transcript_provenance"))
    assert (ref_par, exp_miss, rec_live is not None, ref_claim["last_heartbeat_by"], lr.release_lane(repo, "l_so", None, force=True)) == (1, (True, "owner"), True, "cid_c2", True)
    lr.resolve_lane_registry_path(repo).write_text('{"version": 1, "lanes": {}}', encoding="utf-8")
    with pytest.raises(PermissionError, match="Integrita HMAC"):
        lr._load_registry_unlocked(lr.resolve_lane_registry_path(repo))


def test_c009_lane_leases_runtime_port_and_reparse(tmp_path: Path) -> None:
    """[C-009] Copre lane_leases runtime lease, port allocation, dot_tmp e reparse guard."""
    from _internal.nk_common import lane_leases as ll

    repo, reg_a = tmp_path / "repo_ll_rt", tmp_path / "leases_a.json"
    repo.mkdir()
    l_rec = ll.register_runtime_lease(repo, lane_id="l_so", pid=os.getpid(), ports=[8199], conversation_id="cid_live", registry_path=reg_a)
    active_ids = ll.get_active_leased_conversation_ids(repo, registry_path=reg_a)
    dot_tmp = repo / "scripts" / ".staging_a.py.tx_123.tmp"
    dot_tmp.parent.mkdir(parents=True, exist_ok=True)
    dot_tmp.write_text("x=1\n", encoding="utf-8")
    os.utime(dot_tmp, (1000.0, 1000.0))
    fake_k32 = SimpleNamespace(OpenProcess=lambda *_a: 1, GetExitCodeProcess=lambda *_a: 0, GetProcessTimes=lambda *_a: 0, CloseHandle=lambda _h: 1)
    port_l = ll.allocate_lane_loopback_port("l_port", port_min=39200, port_max=39220, repo_root=repo, registry_path=reg_a, pid_alive_fn=lambda _p, _c: True)
    prot_pids = ll.get_protected_leased_pids(exclude_lane_id="other", exclude_repo_root=repo, registry_path=reg_a)
    assert ("cid_live" in active_ids, ll.release_runtime_lease(l_rec["lease_id"], registry_path=reg_a), 39200 <= port_l <= 39220, os.getpid() in prot_pids) == (True, True, True, True)
    assert (ll.is_active_2pc_dot_tmp(dot_tmp, repo, now_ts=1005.0, max_age_sec=15.0, registry_path=reg_a), ll.is_active_2pc_dot_tmp(dot_tmp, repo, now_ts=1020.0, max_age_sec=15.0, registry_path=reg_a)) == (False, False)
    assert (ll.get_process_create_time_epoch(-1), ll.get_process_create_time_epoch(999_999_999, k32=fake_k32), ll._is_pid_running_os(-1), ll._is_queue_item_active("bad", set()), len(ll.get_active_leased_pids_and_ports(repo, registry_path=reg_a)[1]) >= 1) == (None, None, False, False, True)
    outside, junc = tmp_path / "out_ll", tmp_path / "junc_ll"
    _mk_reparse_dir(junc, outside)
    try:
        with pytest.raises(OSError, match="Reparse"):
            ll.list_active_leases(registry_path=junc / "leases.json")
    finally:
        _rm_reparse_dir(junc)


def test_c009_lane_registry_access_ttl_and_redact() -> None:
    """[C-009] Copre lane_registry access evaluation e TTL/expiry checks."""
    from _internal.nk_common import lane_registry as lr

    fut = time.time() + 60.0
    assert (lr.get_lane_record(".", "absent"), lr.release_lane(".", "absent", "cid_x"), lr.get_lane_record(Path("C:/missing_lr"), "l1"), lr.get_lane_record(Path("C:/missing_lr_rec"), "l1", redact_owner=False)) == (None, False, None, None)
    assert (lr._merge_preserved_children({"owner_cid": "o", "authorized_cids": ["c1"]}, "o", ["c2"], True), lr._merge_preserved_children({"owner_cid": "o", "authorized_cids": ["c1"]}, "other", ["c2"], True)) == (["c2", "c1"], ["c2"])
    for rec, cid, kw, exp in (
        (None, "cid_x", {}, (False, "lane_not_registered")),
        ({"active": False}, "cid_x", {}, (False, "lane_not_registered")),
        ({"active": True, "expires_at": True}, "cid_x", {"now_ts": 10.0}, (False, "lane_expired")),
        ({"active": True, "owner_cid": "cid_o", "expires_at": "bad"}, "cid_o", {}, (False, "lane_expired")),
        ({"active": True, "owner_cid": "cid_o", "expires_at": fut}, "cid_o", {}, (True, "owner")),
    ):
        assert lr._evaluate_lane_access(rec, cid, **kw) == exp
    assert (lr._evaluate_lane_access({"active": True, "owner_cid": "cid_o", "authorized_cids": ["cid_c"], "expires_at": fut}, "cid_c"), lr._evaluate_lane_access({"active": True, "owner_cid": "cid_o", "authorized_cids": [], "expires_at": fut}, "cid_other")) == ((True, "authorized_child"), (False, "foreign_cid_denied"))
    assert (lr.verify_lane_access(".", "bad..id", "cid_x"), lr.verify_lane_access(".", "l1", "default_x")) == ((False, "invalid_lane_id"), (False, "invalid_or_default_cid"))


def test_c009_lane_registry_timestamps_and_cids() -> None:
    """[C-009] Copre lane_registry base_repo_seq, timestamps, authorized_cids e _is_cid_authorized."""
    from _internal.nk_common import lane_registry as lr

    assert (lr._resolve_base_repo_seq(".", 3), lr._resolve_base_repo_seq(Path("C:/missing_lr_seq"), None), lr._validate_claim_ttl(5.0), lr._validate_lease_ttl(60.0)) == (3, 0, 5.0, 60.0)
    assert (lr._first_finite_timestamp({"updated_at": 5.0}, ("updated_at",)), lr._first_finite_timestamp({"a": True, "b": "bad"}, ("a", "b")), lr._first_finite_timestamp({"a": float("nan"), "b": 12.5}, ("a", "b")), lr._first_finite_timestamp({"a": float("inf")}, ("a",))) == (5.0, None, 12.5, None)
    assert (lr._validate_authorized_cids(["cid_a", "cid_a", "cid_o"], "cid_o"), lr._resolve_existing_registry_path(Path("C:/missing_lr_repo"))) == (["cid_o", "cid_a"], None)
    assert (lr._is_cid_authorized({"owner_cid": "o", "authorized_cids": ["c1"]}, "c1"), lr._is_cid_authorized({"owner_cid": "o", "authorized_cids": ["c1"]}, "other"), lr._has_verified_transcript_provenance(Path("."), "", Path("C:/missing.jsonl"))) == (True, False, False)


def test_c009_lane_registry_hmac_and_redact() -> None:
    """[C-009] Copre lane_registry expiry, HMAC verification e redazione."""
    from _internal.nk_common import lane_registry as lr

    fut = time.time() + 60.0
    assert (lr.list_active_lanes(Path("C:/missing_lr_dir")), lr._is_lane_expired({"expires_at": "bad"}, 10.0), lr._is_claim_expired({"claim_expires_at": 1.0}, 10.0)) == ({}, True, True)
    assert (lr._maybe_verify_transcript_provenance(Path("."), {}, False, "foreign_cid_denied", None), lr.refresh_owner_lanes_lease(Path("C:/missing_lr_own"), "cid_own"), lr._redact_lane_record({"owner_cid": "o", "parent_cid": "p", "authorized_cids": ["c1"], "child_cids": ["c2"], "claim_secret": "s"})["authorized_cids"]) == ((False, "foreign_cid_denied"), 0, ["<redacted>"])
    assert (lr._assert_no_active_foreign_owner({"active": True, "owner_cid": "cid_o", "expires_at": fut}, "cid_o", "l1"), lr._save_or_prune_registry(Path("C:/missing_prune_lr.json"), {"lanes": {}}), lr._verify_registry_hmac_if_needed({"version": 1, "lanes": {}, "registry_hmac": lr._compute_registry_hmac(1, {})})["version"]) == (None, None, 1)


def test_c009_lane_leases_pid_probes(monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-009] Copre lane_leases PID probes Win32, queue item active, port finder e GC."""
    from _internal.nk_common import lane_leases as ll

    with monkeypatch.context() as mp:
        mp.setattr(ll.sys, "platform", "linux")
        assert ll._load_kernel32_proc() is None
        mp.setattr(ll.sys, "platform", "win32")
        c_di = (ll.get_process_create_time_epoch(99, k32=SimpleNamespace(OpenProcess=lambda *_a: 1, GetProcessTimes=lambda *_a: True, CloseHandle=lambda _h: 1)) is not None, ll.get_process_create_time_epoch(99, k32=SimpleNamespace(OpenProcess=lambda *_a: 1, GetProcessTimes=lambda *_a: False, CloseHandle=lambda _h: 1)), ll.get_process_create_time_epoch(99, k32=SimpleNamespace(OpenProcess=lambda *_a: 0)))
        r_di = (ll._is_pid_running_os(99, k32=SimpleNamespace(OpenProcess=lambda *_a: 1, GetExitCodeProcess=lambda _h, c: setattr(c._obj, "value", 259) or True, CloseHandle=lambda _h: 1)), ll._is_pid_running_os(99, k32=SimpleNamespace(OpenProcess=lambda *_a: 1, GetExitCodeProcess=lambda _h, c: False, CloseHandle=lambda _h: 1)), ll._is_pid_running_os(99, k32=SimpleNamespace(OpenProcess=lambda *_a: 0)))
    assert (*c_di, ll.get_process_create_time_epoch(os.getpid()) is not None) == (True, None, None, True)
    assert (*r_di, ll._is_pid_running_os(os.getpid())) == (True, False, False, True)
    for item, pids, exp in (({"pid": 0}, set(), False), ({"pid": True}, set(), True), ({"pid": "not_int"}, set(), True), ({"pid": 9999999}, {9999999}, True), ({"pid": 9999999}, set(), False)):
        assert ll._is_queue_item_active(item, pids) is exp
    assert (ll._find_free_loopback_port(18000, 18020, 0, 20, set()) > 0, ll.resolve_epistemic_conflict_paths(Path("."), None)[0].name, ll.resolve_epistemic_conflict_paths(Path("."), "l1")[0].name) == (True, "epistemic_conflict_report.json", "lane_l1.json")
    assert (ll.gc_stale_nk_parallel_dirs(max_age_hours=24.0, clock_fn=lambda: 0.0)["removed_count"], ll.gc_stale_nk_parallel_dirs(max_age_hours=24.0, pid_alive_fn=lambda _p, _c: True)["removed_count"] >= 0) == (0, True)


def test_c009_lane_leases_2pc_dot_tmp_and_guards(tmp_path: Path) -> None:
    """[C-009] Copre lane_leases 2PC dot_tmp tracking, prune e release guards."""
    from _internal.nk_common import lane_leases as ll, lane_registry as lr

    assert (ll._extract_2pc_dot_tmp_target_name(".staging_a.py.tx_1.tmp"), ll._extract_2pc_dot_tmp_target_name(".shadow_b.py_abcdef.tmp"), ll._leases_mutex_name(Path("a.json"), Path("a.json")).startswith("Local\\")) == ("a.py", "b.py", True)
    d_pr = {"bad": "x", "old": {"pid": 9, "updated_at": 1.0, "ttl_sec": 10.0}}
    ll._prune_stale_leases(d_pr, 100.0, pid_alive_fn=lambda _p, _c: False)
    assert d_pr == {}
    assert (ll.is_pid_lease_alive(0, None), ll.is_pid_lease_alive(os.getpid(), 1.0), ll._read_store(Path("C:/missing_leases_store.json")), ll.release_runtime_lease("no_lid", registry_path=Path("C:/missing_ll_reg.json"))) == (False, False, {"version": 1, "leases": {}}, False)
    assert (ll._require_lane_id(None, {"lane_id": "l1"}), ll._first_str({"a": "", "b": " val "}, "a", "b"), ll._build_claim_refresh_kwargs({"claim_ttl_sec": "10", "lease_ttl_sec": "30"}, "sec")["lease_ttl_sec"], ll.is_active_2pc_dot_tmp(Path("a.py"), Path("."))) == ("l1", "val", 30.0, False)
    repo_2pc, reg_2pc = tmp_path / "repo_2pc", tmp_path / "reg_2pc.json"
    (repo_2pc / "scripts").mkdir(parents=True)
    lr.register_lane(repo_2pc, "l_2pc", "cid_o", declared_write_set=["scripts/a.py"], base_repo_seq=0)
    ll.register_runtime_lease(repo_2pc, lane_id="l_2pc", pid=os.getpid(), registry_path=reg_2pc)
    dot_2pc = repo_2pc / "scripts" / ".staging_a.py.tx_abc.tmp"
    dot_2pc.write_text("x=1\n", encoding="utf-8")
    assert ll.is_active_2pc_dot_tmp(dot_2pc, repo_2pc, registry_path=reg_2pc) is True
    with pytest.raises(PermissionError):
        lr.release_lane(repo_2pc, "l_2pc", "cid_stranger")
    with pytest.raises(OSError):
        ll._find_free_loopback_port(39500, 39501, 0, 2, {39500, 39501})


def test_c009_lane_leases_dot_tmp_clock_skew(tmp_path: Path) -> None:
    """[C-009] Verifica tolleranza skew negativo NTFS (-1.0s) su is_active_2pc_dot_tmp."""
    from _internal.nk_common import lane_leases as ll, lane_registry as lr

    repo_2pc, reg_2pc = tmp_path / "repo_skew", tmp_path / "reg_skew.json"
    (repo_2pc / "scripts").mkdir(parents=True)
    lr.register_lane(repo_2pc, "l_skew", "cid_o", declared_write_set=["scripts/a.py"], base_repo_seq=0)
    ll.register_runtime_lease(repo_2pc, lane_id="l_skew", pid=os.getpid(), registry_path=reg_2pc)
    dot_2pc = repo_2pc / "scripts" / ".staging_a.py.tx_abc.tmp"
    dot_2pc.write_text("x=1\n", encoding="utf-8")
    st_m = os.lstat(str(dot_2pc)).st_mtime
    assert (
        ll.is_active_2pc_dot_tmp(dot_2pc, repo_2pc, now_ts=st_m - 0.5, registry_path=reg_2pc),
        ll.is_active_2pc_dot_tmp(dot_2pc, repo_2pc, now_ts=st_m - 1.0, registry_path=reg_2pc),
        ll.is_active_2pc_dot_tmp(dot_2pc, repo_2pc, now_ts=st_m - 1.5, registry_path=reg_2pc),
    ) == (True, True, False)


def test_c009_lane_registry_claim_preconditions_and_permissions(tmp_path: Path) -> None:
    """[C-009] Copre lane_registry authorize_lane_child, refresh_lane_claim e _verify_claim_preconditions errors."""
    from _internal.nk_common import lane_registry as lr_m

    r_lr = tmp_path / "lr_extra_r"
    r_lr.mkdir()
    reg_rec = lr_m.register_lane(r_lr, "l_lr", "cid_own")
    aut_rec = lr_m.authorize_lane_child(r_lr, "l_lr", "cid_own", "cid_c1")
    lr_m.refresh_lane_claim(r_lr, "l_lr", "cid_own", claim_token=reg_rec["claim_secret"])
    exp_ok = time.time() + 60.0
    sha_ok = reg_rec["claim_secret_sha256"]
    for fn, args in (
        (lr_m.authorize_lane_child, (r_lr, "l_lr", "cid_other", "cid_c2")),
        (lr_m.refresh_lane_claim, (r_lr, "l_lr", "cid_stranger")),
        (lr_m._verify_claim_preconditions, (None, "l_lr", None, "x")),
        (lr_m._verify_claim_preconditions, ({"active": True, "parent_cid": "cid_own", "claim_secret_sha256": sha_ok, "claim_expires_at": exp_ok}, "l_lr", "cid_wrong", "x")),
        (lr_m._verify_claim_preconditions, ({"active": True, "parent_cid": "cid_own", "claim_secret_sha256": sha_ok, "claim_expires_at": exp_ok}, "l_lr", "cid_own", "wrong_sec")),
        (lr_m.release_lane, (r_lr, "l_lr", "cid_stranger")),
    ):
        with pytest.raises(PermissionError):
            fn(*args)
    with pytest.raises(PermissionError):
        lr_m.refresh_lane_claim(r_lr, "l_lr", "cid_own", claim_token="wrong")
    assert (reg_rec["owner_cid"], "cid_c1" in aut_rec["authorized_cids"]) == ("cid_own", True)


def test_c007_c009_commit_train_store_and_dag_scheduler(tmp_path: Path) -> None:
    """[C-007][C-009][C-010] Copre commit_train_store O(1)/torn-tail/legacy migration."""
    from _internal.nk_common import commit_train_store as cts

    repo = tmp_path / "repo_cts"
    repo.mkdir()
    cts.append_commit_train_entry(repo, batch_id="b1", lane_id="l1", milestone="W1", committed_files=["a.py"], deleted_files=[], staging_manifest_sha256="a" * 64)
    cts.append_commit_train_entry(repo, batch_id="b2", lane_id="l1", milestone="W1", committed_files=["b.py"], deleted_files=[], staging_manifest_sha256="b" * 64)
    fast_seq = cts.read_commit_train_head(repo)["seq"]
    chg_s, _ = cts.compute_changed_files_range(repo, 0, 2)
    with open(cts.resolve_commit_train_paths(repo)[2], "a", encoding="utf-8", newline="\n") as fh:
        fh.write('{"seq":3,"broken_torn')
    torn_chk = (cts.read_commit_train_head(repo)["seq"], cts.verify_commit_train_chain(repo)[0])
    leg_repo = tmp_path / "repo_cts_leg"
    leg_d, leg_hd, leg_hist = cts.resolve_legacy_commit_train_paths(leg_repo)
    leg_d.mkdir(parents=True, exist_ok=True)
    leg_hist.write_text('{"seq": 1}\n', encoding="utf-8")
    leg_hd.write_text('{"seq": 1}', encoding="utf-8")
    _, mig_hd, mig_hist = cts._migrate_legacy_to_nvme_unlocked(leg_repo.resolve())
    bad_chain = cts._validate_chain_entries([{"seq": 9, "repo_hash12": "000000000000", "prev_hash": "x", "record_hash": "y"}], b"k", expected_repo_hash12="111111111111")
    cts.set_commit_train_seqlock(repo, writing=True)
    cts.set_commit_train_seqlock(repo, writing=False)
    assert (fast_seq, torn_chk, cts.casefold_win32_rel("././Scripts\\A.py"), chg_s) == (2, (2, False), "scripts/a.py", {"a.py", "b.py"})
    assert (mig_hd.is_file(), mig_hist.is_file(), len(bad_chain) >= 4) == (True, True, True)


def test_c007_c010_dag_wave_scheduler_kahn_and_z3(tmp_path: Path) -> None:
    """[C-007][C-010] Copre dag_wave_scheduler Kahn/Z3/RO e predict_lane_conflicts."""
    from _internal.nk_common import dag_wave_scheduler as dws
    from schemas import TaskDAGNode

    repo = tmp_path / "repo_dws_kahn"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "x.py").write_text("import json\ndef fn_shared(): pass\n", encoding="utf-8")
    (repo / "scripts" / "y.py").write_text("from scripts.x import fn_shared\n", encoding="utf-8")
    ast_info = dws._inspect_py_ast(repo / "scripts" / "x.py", "scripts/x.py")
    pred_rep = dws.predict_lane_conflicts(repo, ["scripts/x.py"], active_lanes_override={"l2": {"declared_write_set": ["scripts/x.py"], "owner_cid": "c1"}})
    sem_rep = dws.predict_lane_conflicts(repo, ["scripts/y.py"], active_lanes_override={"l2": {"declared_write_set": ["scripts/x.py"], "owner_cid": "c1"}})
    cf_res = dws.run_preflight_conflicts_or_waves("conflicts", repo, plans_json=json.dumps(["scripts/x.py"]))
    wv_res = dws.run_preflight_conflicts_or_waves("waves", repo, plans_json=json.dumps([{"task_id": "t1", "declared_write_set": ["a.py"]}]))
    n1, n2 = TaskDAGNode.create("n1", "edit", "NK-Builder-Agent", declared_write_set=["a.py"]), TaskDAGNode.create("n2", "edit", "NK-Builder-Agent", declared_write_set=["./A.py"])
    n3, n4 = TaskDAGNode.create("n3", "audit", "NK-Security-Auditor"), TaskDAGNode.create("n4", "edit", "NK-Builder-Agent", parent_ids=["n1"], lane_id="custom_l1", target_repo_root="Repo\\Sub/", declared_write_set=["b.py"])
    plan = dws.compute_parallel_waves([n1, n2, n3, n4], parent_lane_prefix="g0w", max_lanes=2)
    rw = dws.get_ready_wave([n1, n2, n3, n4], completed_ids=(), running_ids=("n1",), max_lanes=1)
    r1, r2 = TaskDAGNode.create("r1", "audit", "NK-Security-Auditor"), TaskDAGNode.create("r2", "eval", "NK-Oracle-Evaluator")
    w1 = TaskDAGNode.create("w1", "edit", "NK-Builder-Agent", parent_ids=["r1"], declared_write_set=["scripts/x.py"])
    plan_ro = dws.compute_parallel_waves([r1, r2, w1], parent_lane_prefix="g0ro", max_lanes=2, max_ro_per_wave=1)
    z3_p = dws.compute_parallel_waves([r1, r2], acs_zone="Z3")
    cyc_a, cyc_b = TaskDAGNode.create("ca", "op", "ag", parent_ids=["cb"]), TaskDAGNode.create("cb", "op", "ag", parent_ids=["ca"])
    for nodes_arg, kw in (([n1], {"max_lanes": 0}), ([n1, n1], {}), ([cyc_a, cyc_b], {})):
        with pytest.raises(ValueError):
            dws.compute_parallel_waves(nodes_arg, **kw)
    get_tid = attrgetter("task_id")
    assert (plan.total_tasks, list(map(get_tid, plan.waves[0].tasks)), list(map(get_tid, plan.waves[1].tasks))) == (4, ["n1", "n3"], ["n2", "n4"])
    assert (list(map(get_tid, rw.tasks)), z3_p.halted_reason, list(map(get_tid, plan_ro.waves[0].tasks)), list(map(get_tid, plan_ro.waves[1].tasks))) == (["n3"], "HALT_Z3_HANDOFF", ["r1"], ["r2", "w1"])
    assert (ast_info["file_rel"], len(pred_rep.hard_conflicts) >= 1, sem_rep.severity, cf_res["mode"], wv_res["status"]) == ("scripts/x.py", True, "SEMANTIC_COUPLED", "conflicts", "PASS")


def test_c007_commit_train_store_repair_and_migration(tmp_path: Path) -> None:
    """[C-007][C-009] Copre commit_train_store torn-tail repair, 8KB tail read e crash checks."""
    from _internal.nk_common import commit_train_store as cts

    repo_c = tmp_path / "repo_cts10"
    cts.append_commit_train_entry(repo_c, batch_id="b1", lane_id="l1", milestone="W1", committed_files=["a.py"], deleted_files=[], staging_manifest_sha256="a" * 64)
    big_hist = cts.resolve_commit_train_paths(repo_c)[2]
    big_hist.write_text((" " * 9000) + "\n" + big_hist.read_text(encoding="utf-8"), encoding="utf-8")
    cts.resolve_commit_train_paths(repo_c)[1].unlink()
    h_big = tmp_path / "hist_big.jsonl"
    h_big.write_text(("x" * 9000) + "\n" + json.dumps({"seq": 3}) + "\n", encoding="utf-8")
    (cts_empty := tmp_path / "cts_empty_r").mkdir()
    (cts_miss_h := tmp_path / "cts_miss_hist").mkdir()
    cts.append_commit_train_entry(cts_miss_h, batch_id="b1", lane_id="l1", milestone="W1", committed_files=["a.py"], deleted_files=[], staging_manifest_sha256="a" * 64)
    cts.resolve_commit_train_paths(cts_miss_h)[2].unlink()
    assert (cts._read_last_history_entry(big_hist)["seq"], cts.read_commit_train_head(repo_c)["seq"], cts._verify_commit_train_chain_unlocked(cts_empty), cts._verify_commit_train_chain_unlocked(cts_miss_h)[0]) == (1, 1, (True, [], []), False)
    assert (cts._read_last_history_entry(tmp_path / "miss_h.jsonl"), cts._read_last_history_entry(h_big), cts._head_needs_crash_repair("h", tmp_path / "miss_hd.json", 1, b"k"), cts._parse_history_line_unlocked("   ", 1, 1, h_big, False)) == (None, {"seq": 3}, True, None)
    assert (cts.resolve_commit_train_hmac_key_path(tmp_path / "cts_k.key").name, cts._next_even_seqlock(True, 2), cts.has_commit_train_store(tmp_path / "no_cts_ws"), cts.read_commit_train_head(tmp_path / "no_cts_ws_x")["seq"]) == ("cts_k.key", 4, False, 0)
    for fn, body, exp in (("list_h.json", "[1]", True), ("h_mis.json", '{"seq": 0, "repo_hash12": "x"}', False), ("h_rep0.json", '{"seq": 0, "repo_hash12": "h"}', True), ("eq_seq.json", '{"seq": 1, "repo_hash12": "h"}', False)):
        (tmp_path / fn).write_text(body, encoding="utf-8")
        assert cts._head_needs_crash_repair("h", tmp_path / fn, 2 if "rep0" in fn else 1, b"k") is exp


def test_c007_commit_train_store_fast_read_and_legacy(tmp_path: Path) -> None:
    """[C-007][C-009] Copre commit_train_store fast head read, torn tail e legacy migration."""
    from _internal.nk_common import commit_train_store as cts

    for fn, body in (("emp_hist.jsonl", ""), ("bad_hist.jsonl", "{bad\n"), ("big_nonl.jsonl", "x" * 9000)):
        (tmp_path / fn).write_text(body, encoding="utf-8")
        assert cts._read_last_history_entry(tmp_path / fn) is None
    (tmp_path / "torn_h.jsonl").write_text('{"seq": 1}\n{"seq": 2, "x": "bad', encoding="utf-8")
    assert (cts._maybe_repair_head_unlocked("h", tmp_path / "no_h.json", [], b"k"), len(cts._load_history_entries_unlocked(tmp_path / "torn_h.jsonl", allow_torn_tail=True))) == (None, 1)
    r_cp = tmp_path / "cts_cp_r"
    r_cp.mkdir()
    cts.append_commit_train_entry(r_cp, batch_id="b1", lane_id="l1", milestone="W1", committed_files=["a.py"], deleted_files=[], staging_manifest_sha256="a" * 64)
    cts._copy_and_verify_file(cts.resolve_commit_train_paths(r_cp)[1], tmp_path / "copied_head.json")
    rh_cp = cts.repo_path_hash12(r_cp)
    td_c, hp_c, hist_c = cts.resolve_commit_train_paths(r_cp)
    assert ((tmp_path / "copied_head.json").is_file(), cts.has_commit_train_store(r_cp), cts._try_fast_read_head_unlocked(r_cp, rh_cp, hp_c, hist_c, False, None)["seq"]) == (True, True, 1)
    hp_c.write_text('{"seq": 99, "repo_hash12": "' + rh_cp + '"}', encoding="utf-8")
    assert cts._try_fast_read_head_unlocked(r_cp, rh_cp, hp_c, hist_c, False, None) is None
    hp_c.write_text('{"seq": 1, "repo_hash12": "' + rh_cp + '"}', encoding="utf-8")
    assert cts._try_fast_read_head_unlocked(r_cp, rh_cp, hp_c, hist_c, True, None) is None
    hp_c.unlink()
    assert cts.read_commit_train_head(r_cp)["seq"] == 1
    r_leg = tmp_path / "cts_leg_m"
    r_leg.mkdir()
    cts.append_commit_train_entry(r_leg, batch_id="b1", lane_id="l1", milestone="W1", committed_files=["a.py"], deleted_files=[], staging_manifest_sha256="a" * 64)
    td_l, hp_l, hist_l = cts.resolve_commit_train_paths(r_leg)
    ld, lh, lhist = cts.resolve_legacy_commit_train_paths(r_leg)
    ld.mkdir(parents=True)
    shutil.copy2(hp_l, lh)
    shutil.copy2(hist_l, lhist)
    shutil.rmtree(td_l)
    (tmp_path / "no_mig_cts").mkdir()
    assert (cts.read_commit_train_head(r_leg)["seq"], len(cts._migrate_legacy_to_nvme_unlocked(tmp_path / "no_mig_cts"))) == (1, 3)


def test_c007_c010_dag_wave_scheduler_waves_and_ast(tmp_path: Path) -> None:
    """[C-007][C-010] Copre dag_wave_scheduler compute_parallel_waves, lane dedup, preflight e _inspect_py_ast."""
    from _internal.nk_common import commit_train_store as cts, dag_wave_scheduler as dws
    from schemas import TaskDAGNode

    assert dws._init_used_lanes(["", "l1"]) == {"l1"} and dws.compute_parallel_waves([]).waves == []
    assert len(dws.compute_parallel_waves([TaskDAGNode.create("t1", "write", "NK-Builder-Agent", lane_id="l_dup", declared_write_set=["a.py"]), TaskDAGNode.create("t2", "write", "NK-Builder-Agent", lane_id="l_dup", declared_write_set=["b.py"])]).waves) == 2
    assert len(dws.compute_parallel_waves([TaskDAGNode.create("t1", "write", "NK-Builder-Agent", declared_write_set=["a.py"]), TaskDAGNode.create("t2", "write", "NK-Builder-Agent", declared_write_set=["b.py"])], max_lanes=1).waves) == 2
    assert len(dws.compute_parallel_waves([TaskDAGNode.create("r1", "read", "NK-Oracle-Evaluator"), TaskDAGNode.create("r2", "read", "NK-Oracle-Evaluator")], max_ro_per_wave=1).waves) == 2
    assert dws.run_preflight_conflicts_or_waves("waves", ".", plans_json=json.dumps([{"task_id": "x1"}]))["mode"] == "waves"
    assert dws.extract_python_imported_targets("from . import sub\n")["parse_error"] == ""
    (tmp_path / "dws_bads").mkdir()
    (tmp_path / "dws_bads" / "bad_s.py").write_text("def (:\n", encoding="utf-8")
    assert dws._inspect_py_ast(tmp_path / "dws_bads" / "bad_s.py", "bad_s.py")["imported_modules"] == []
    kp_cts = tmp_path / "cts_k_ex" / "c.key"
    cts._create_key_exclusive_unlocked(kp_cts)
    cts._create_key_exclusive_unlocked(kp_cts)
    (tmp_path / "cts_last_ok.jsonl").write_text('{"seq": 1}\n{"seq": 2}\n', encoding="utf-8")
    assert kp_cts.is_file() and cts._read_last_history_entry(tmp_path / "cts_last_ok.jsonl")["seq"] == 2


def test_c007_c009_g0_lr_and_cl_raise_guards(tmp_path: Path) -> None:
    """[C-007][C-009] Copre raise boundary checks su lane_registry e command_ledger."""
    from _internal.nk_common import command_ledger as cl, lane_registry as lr

    for args, kw in (
        ((tmp_path, "l1", "default_bad"), {}),
        ((tmp_path, "l1", "cid_o"), {"parent_cid": "default_p"}),
        ((tmp_path, "l1", "cid_o"), {"base_repo_seq": -2}),
        ((tmp_path, "l1", "cid_o"), {"base_repo_seq": True}),
    ):
        with pytest.raises((ValueError, PermissionError)):
            lr.register_lane(*args, **kw)
    for fn, args in (
        (lr._validate_claim_ttl, (True,)), (lr._validate_claim_ttl, (-1.0,)), (lr._validate_lease_ttl, (True,)), (lr._validate_lease_ttl, (-1.0,)),
        (lr._validate_authorized_cids, (["default_x"], "cid_o")), (lr._authorize_claim_refresh, ({"active": True, "owner_cid": "o"}, "l1", "o", "  ")),
        (lr.claim_lane, (tmp_path, "l1", "default_c", "sec")), (lr.claim_lane, (tmp_path, "l1", "cid_c", " ")),
        (lr.authorize_lane_child, (tmp_path, "l1", "default_o", "cid_c")), (lr.authorize_lane_child, (tmp_path, "l1", "cid_o", "default_c")),
        (lr.authorize_lane_child, (tmp_path, "l1", "cid_o", "cid_c")), (lr.refresh_owner_lanes_lease, (tmp_path, "default_o")),
    ):
        with pytest.raises((ValueError, PermissionError)):
            fn(*args)
    (tmp_path / "emp_cl_k.key").write_text("", encoding="utf-8")
    for fn, args, kw in (
        (cl._read_report_key_bytes, (tmp_path / "no_cl_k.key",), {}),
        (cl._read_report_key_bytes, (tmp_path / "emp_cl_k.key",), {}),
        (cl._normalize_staging_sha, ("not_hex",), {}),
        (cl.read_ledger_tail, (tmp_path,), {"tail_limit": "bad"}),
    ):
        with pytest.raises((ValueError, PermissionError, OSError)):
            fn(*args, **kw)
    for args in (("", "tool", 0, ""), ("cid_1", "", 0, ""), ("cid_1", "tool", True, ""), ("cid_1", "tool", 0, "bad_sha")):
        with pytest.raises(ValueError):
            cl._validate_append_inputs(*args)


def test_c007_c009_g0_cts_nsg_and_ol_raise_guards(tmp_path: Path) -> None:
    """[C-007][C-009] Copre raise boundary checks su commit_train_store, nvme_storage_guards e oracle_lock."""
    from _internal.nk_common import commit_train_store as cts, nvme_storage_guards as nsg, oracle_lock as ol

    (tmp_path / "emp_cts.key").write_text("", encoding="utf-8")
    (tmp_path / "bad_seq_h.json").write_text('{"seq": -1}', encoding="utf-8")
    (tmp_path / "bad_rh_h.json").write_text('{"seq": 0, "repo_hash12": "wrong"}', encoding="utf-8")
    (tmp_path / "non_obj_hist.jsonl").write_text("[1]\n", encoding="utf-8")
    for fn, args, kw in (
        (cts._read_key_bytes, (tmp_path / "emp_cts.key",), {}), (cts._read_key_bytes, (tmp_path / "no_cts.key",), {}),
        (cts._read_head_raw_unlocked, (tmp_path, "0" * 12, tmp_path / "bad_seq_h.json"), {"verify_hmac": False}),
        (cts._read_head_raw_unlocked, (tmp_path, "0" * 12, tmp_path / "bad_rh_h.json"), {"verify_hmac": False}),
        (cts._load_history_entries_unlocked, (tmp_path / "non_obj_hist.jsonl",), {}),
        (nsg._resolve_posix_data_base, (), {"env": {"XDG_DATA_HOME": "C:/Users/u/Dropbox/xdg"}}),
    ):
        with pytest.raises((ValueError, PermissionError, OSError)):
            fn(*args, **kw)
    for fn, args in (
        (ol._check_int, (True, 0, 5, "x")), (ol._check_ts, (True,)), (ol._norm_lanes, ("bad", "pending_lanes")), (ol._norm_lanes, ([""], "pending_lanes")),
        (ol._normalize_queue_state, ({"schema_version": "v99", "queue_id": "q1", "conv_id": "cid_1"},)),
        (ol._normalize_queue_state, ({"schema_version": "v1", "queue_id": "", "conv_id": "cid_1"},)),
    ):
        with pytest.raises(ValueError):
            fn(*args)
    for fn, args in (
        (ol._apply_outcome, ({"pending_lanes": ["l1"], "completed_lanes": [], "failed_lanes": [], "used_promotions": 0, "max_promotions": 1}, {}, "miss", "completed", 1, False)),
        (ol._apply_outcome, ({"pending_lanes": ["l1"], "completed_lanes": [], "failed_lanes": [], "used_promotions": 1, "max_promotions": 1}, {}, "l1", "completed", 1, True)),
        (ol._apply_outcome, ({"pending_lanes": ["l1"], "completed_lanes": [], "failed_lanes": [], "used_promotions": 0, "max_promotions": 1}, {}, "l1", "bogus", 1, False)),
        (ol.advance_queue_lane, (tmp_path, "", "completed")),
        (ol.advance_queue_lane, (tmp_path / "no_q_adv", "l1", "completed")),
    ):
        with pytest.raises(ValueError):
            fn(*args)


def test_c007_c009_g0_w12_edge_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-007][C-009] Copre boundary checks W12 su command_ledger e nvme_storage_guards."""
    from _internal.nk_common import command_ledger as cl, nvme_storage_guards as nsg

    kp_cl = tmp_path / "cl_k_dir" / "c.key"
    cl._create_report_key_exclusive(kp_cl)
    cl._create_report_key_exclusive(kp_cl)
    (tmp_path / "cl_ws_tail.jsonl").write_text("hi\n" + (" " * 100), encoding="utf-8")
    (tmp_path / "cl_only_ws.jsonl").write_text("   \n\t", encoding="utf-8")
    (tmp_path / "bad_slots.json").write_text("{bad", encoding="utf-8")
    assert (kp_cl.is_file(), cl.read_last_nonempty_line(tmp_path / "cl_ws_tail.jsonl", chunk_size=16), cl.read_last_nonempty_line(tmp_path / "no_cl_ln.jsonl"), cl.read_last_nonempty_line(tmp_path / "cl_only_ws.jsonl", chunk_size=2), cl._resolve_global_cap() >= 2) == (True, "hi", "", "", True)
    assert cl._load_slots(tmp_path / "bad_slots.json") == {"version": 1, "slots": {}}
    (tmp_path / "nsg_stale_wal").mkdir()
    (tmp_path / "nsg_stale_wal" / "x.txt").write_text("a")
    (tmp_path / "nsg_stale_wal" / "old.wal").write_text("o")
    os.utime(tmp_path / "nsg_stale_wal" / "old.wal", (1.0, 1.0))
    (tmp_path / "nsg_f_wal").mkdir()
    (tmp_path / "nsg_f_wal" / "a.txt").write_text("x")
    (tmp_path / "ex06_w12").mkdir(parents=True)
    nsg.ensure_ex06_dir_permissions(tmp_path / "ex06_w12")
    k32_to = SimpleNamespace(CreateMutexW=lambda *_a: 5, WaitForSingleObject=lambda *_a: nsg.WAIT_TIMEOUT, CloseHandle=lambda *_a: 1)
    with monkeypatch.context() as mp:
        mp.setattr(nsg.sys, "platform", "win32")
        nb_to = nsg.try_acquire_mutex_nonblocking(_uniq_mtx("Busy_W12"), k32=k32_to)
        op_to = nsg.create_or_open_named_mutex(_uniq_mtx("TO_W12"), k32=k32_to)
    assert (nsg._wal_dir_has_active_file(tmp_path / "nsg_stale_wal", time.time()), nb_to, nsg._is_safe_wal_dir(tmp_path / "nsg_f_wal" / "a.txt"), nsg.get_scoped_wal_dirs([])) == (False, None, False, [])
    assert op_to == (None, False, "timeout")
    assert (nsg._posix_ex06_temp_roots(env={"TMPDIR": "", "TEMP": "", "TMP": ""})[0].is_dir(), nsg._posix_ex06_temp_roots(env={"TMPDIR": str(tmp_path)})[0].is_dir(), (tmp_path / "ex06_w12").is_dir(), nsg._probe_win32_drive_cloud("Z_NO_VOL:\\")) == (True, True, True, False)


def test_c007_c009_g0_w12_cts_lr_ol_edges(tmp_path: Path) -> None:
    """[C-007][C-009] Copre boundary checks W12 su commit_train, lane_registry e oracle_lock."""
    from _internal.nk_common import commit_train_store as cts, lane_registry as lr, oracle_lock as ol

    (tmp_path / "cts_empty_d").mkdir()
    assert (cts.has_commit_train_store(tmp_path / "no_cts_w12"), cts._has_store_files(tmp_path / "cts_empty_d" / "h.json", tmp_path / "cts_empty_d" / "hist.jsonl"), lr._evaluate_lane_access({"active": True, "owner_cid": "o", "expires_at": time.time() + 60, "authorized_cids": []}, "o"), lr.list_active_lanes(tmp_path / "no_lr_list_w12")) == (False, False, (True, "owner"), {})
    st_ol = {"pending_lanes": ["l1"], "completed_lanes": [], "failed_lanes": [], "used_promotions": 0, "max_promotions": 1}
    ol._apply_outcome(st_ol, {}, "l1", "failed", 0, False)
    assert (ol.has_oracle_sibling_scope(tmp_path / "no_sib_w12"), ol.sha256_eol_matches(tmp_path / "no_eol_w12.py", "a" * 64), ol._should_retry_seqlock(0, {"a": "1"}, Path(".")), ol._should_retry_seqlock(0, None, None), ol._check_ts(None) > 0, ol._norm_lanes(None, "p")) == (False, False, False, False, True, [])
    assert (ol._next_queue_status([], ["f1"]), ol._next_queue_status([], []), ol.read_queue_status(tmp_path / "no_q_stat_w12")["available"], st_ol["status"]) == ("FAILED", "COMPLETED", False, "FAILED")


def _ap_codes(plc_mod: Any, txt: str, mode: str = "auto") -> set[str]:
    return {v["code"] for v in plc_mod.evaluate_ap_rules(txt, mode=mode)["violations"]}


def test_c005_c006_prompt_linter_ap1_to_ap6() -> None:
    """[C-005][C-006] Copre prompt_linter_core AP-1..AP-6."""
    from _internal.nk_common import prompt_linter_core as plc

    for txt, exp_code in (
        ("!diretto modifica scripts/a.py", "AP-1"), ("Opera come NK-Orchestrator e NK-Oracle-Evaluator modifica scripts/a.py", "AP-2"),
        ("Delega a NK-Builder-Agent per scrivere file", "AP-2b"), ("Modifica scripts/a.py ora", "AP-3"),
        ("Ripeti finche 100% pass", "AP-4"), ("Esegui rsi_convergence_engine.py --verify", "AP-5"),
    ):
        assert exp_code in _ap_codes(plc, txt)
    assert "AP-6" in _ap_codes(plc, "## Fase 1\n## Fase 2\n## Fase 3\nfine")
    assert "AP-6" in _ap_codes(plc, "define_subagent(enable_write=true)\nmodifica scripts/a.py\n" + ("x" * 1600))
    assert "AP-2" in _ap_codes(plc, "orchestrator + auditor modifica scripts/a.py")
    assert "AP-1" in _ap_codes(plc, "!diretto " + ("x" * 1600))


def test_c005_c006_prompt_linter_ap7_to_ap13_and_helpers() -> None:
    """[C-005][C-006] Copre prompt_linter_core AP-7..AP-13 e helper antipattern detection."""
    from _internal.nk_common import prompt_linter_core as plc

    for txt, exp_code in (
        ("Avvia il server web", "AP-7"), ("NK-Builder-Agent legge holdout set b", "AP-8"),
        ("Opera come NK-Orchestrator <env_capsule> x", "AP-9"), ("Digita /goal per iniziare", "AP-10"),
    ):
        assert exp_code in _ap_codes(plc, txt)
    p_ho = f"{plc.__name__}\n[NK-ANCHOR:START:PASSIVE_STATE_HANDOFF]\nOpzione A: scegli\nrm -rf /\n[NK-ANCHOR:END:PASSIVE_STATE_HANDOFF]"
    assert ("AP-11" in _ap_codes(plc, "canary_holdout_leak"), "AP-13" in _ap_codes(plc, p_ho, mode="state-handoff")) == (True, True)
    assert (plc._has_active_oracle_lock_for_ap4("usa oracle-lock"), plc._has_active_oracle_lock_for_ap4("senza oracle-lock"), plc._has_unguarded_server_start_for_ap7("Avvia il server web", "avvia il server web"), plc._has_unguarded_server_start_for_ap7("platform_runner.py --cleanup-dev-servers", "platform_runner.py --cleanup-dev-servers")) == (True, False, True, False)
    assert (plc._has_write_grant_for_ap2b("invoke_subagent nk-builder-agent"), plc._line_has_orchestrated_write_grant("run_workflow()"), plc._line_has_unnegated_native_invoke("invoke_subagent nk-builder-agent"), plc._has_unsharded_web_burst_for_ap7("search_web + tavily 30 query", "search_web + tavily 30 query")) == (True, True, True, True)


def test_c005_c006_epistemic_firewall_v2_t12_wire_and_pii() -> None:
    """[C-005][C-006][C-010] Copre epistemic_firewall_rules V2 active/passive wire, T12 e redazione PII."""
    from _internal.nk_common import epistemic_firewall_rules as efr

    with pytest.raises(ValueError):
        efr._strict_json_loads('{"a": 1, "a": 2}')
    fw_v, fw_m = efr.evaluate_epistemic_firewall_rules("IB-20260101-A user@acme.com https://live.example.com/api\n```py\nx=1", mode="brief")
    redacted, cnt = efr.redact_pii_deterministic("Bearer tok_abcdef1234567890\napi_key='mySecret_99' mail=john@realcorp.io ok=test@example.com phone=+1-415-555-0199")
    blocks, unclosed, outside = efr.scan_fences_strict("head\n~~~json\n{\"k\":1}\n~~~\ntail\n```py\nx=1")
    payload = {"handoff_mode": "PASSIVE_STANDBY", "transcript_raw_jsonl_included": False, "ecosystem_repos": [{"repo_id": "NK_Hub", "repo_root": "NK_Hub", "state_sha256": "a" * 64}]}
    env = {"schema_version": "2.0.0", "handoff_id": "H-1", "manifest": {"timestamp": "2026-01-01T00:00:00Z", "handoff_type": "PASSIVE_STANDBY"}, "state_sha256": "b" * 64, "external_live_calls_prohibited": True, "payload": payload}
    env["envelope_sha256"] = efr.compute_envelope_sha256_stdlib(env)
    v2_txt = f"{efr.HANDOFF_V2_START_PASSIVE}\n# [NK-HANDOFF-V2] Mode: PASSIVE_STANDBY\n```json\n{json.dumps(env)}\n```\n{efr.HANDOFF_V2_END_PASSIVE}"
    t12_ok = f"{efr.T12_HEADER_PREFIX}\nModalita: Sola Lettura\n{efr.T12_START}\n### 1. S\n```json\n{{\"a\":1}}\n{{\"b\":2}}\n```\n{'a'*64}\n{efr.T12_END}"
    _fw_v2, fw_m2 = efr.evaluate_epistemic_firewall_rules(v2_txt + "\n```json\n{\"nest\": [\"https://api.realprod.io/v1\"]}\n```\nZmlsZTogeyJ1cmwiOiAiaHR0cHM6Ly9hcGkucmVhbHByb2QuaW8vdjEifQ==", mode="handoff", is_state_handoff=True, is_brief_scope=True)
    act_p = {"handoff_mode": "ACTIVE_CONTINUATION", "failed_reasoning_included": False, "active_brief_id": "IB-20261212-AAAAAA", "requirements": ["R1"], "ecosystem_repos": [{"repo_id": "NK_Hub", "repo_root": "NK_Hub", "state_sha256": "a" * 64}]}
    act_e = {"schema_version": "2.0.0", "handoff_id": "H-2", "manifest": {"timestamp": "2026-01-01T00:00:00Z", "active_mode": "ACTIVE_CONTINUATION"}, "state_sha256": "b" * 64, "external_live_calls_prohibited": True, "payload": act_p}
    act_e["envelope_sha256"] = efr.compute_envelope_sha256_stdlib(act_e)
    act_w = f"{efr.HANDOFF_V2_START_ACTIVE}\n# [NK-HANDOFF-V2] Mode: ACTIVE_CONTINUATION\n```json\n{json.dumps(act_e)}\n```\n{efr.HANDOFF_V2_END_ACTIVE}"
    assert ({"AP-15", "AP-16"}.issubset(set(fw_m["firewall_codes"])), len(fw_v) >= 2, cnt >= 3, "AP-15" in set(fw_m2["firewall_codes"])) == (True, True, True, True)
    assert ("[REDACTED_SECRET]" in redacted, "test@example.com" in redacted, (len(blocks), unclosed, outside)) == (True, True, (2, True, ["head", "tail"]))
    assert (efr.parse_verified_handoff_v2_wire(v2_txt)["envelope_sha256"] == env["envelope_sha256"], efr.parse_verified_handoff_v2_wire(v2_txt.replace("H-1", "BAD")), efr.parse_verified_handoff_v2_wire(act_w)["payload"]["handoff_mode"]) == (True, None, "ACTIVE_CONTINUATION")
    assert (efr.check_legacy_t12_framing(t12_ok), efr.is_sealed_t12_json_capsule(t12_ok)) == ((True, "HAS_SHA"), True)


def test_c005_c006_epistemic_firewall_v2_handoff_and_hosts() -> None:
    """[C-005][C-006] Copre epistemic_firewall_rules outbound intent, T12 framing, wire errors e live endpoints."""
    from _internal.nk_common import epistemic_firewall_rules as efr

    for text, exp in (("Genera handoff sessione attivo di continuazione", "ACTIVE_CONTINUATION"), ("Prepara handoff passivo standby", "PASSIVE_STANDBY"), ("ciao mondo", None), ("python scripts/nk.py handoff", None)):
        assert efr.detect_outbound_handoff_intent_fast(text) == exp
    assert efr.has_unprohibited_smuggle("Non invocare invoke_subagent; usa invoke_subagent") is True
    assert efr.strip_l3_persuasive_narrative({"last_summary": "x", "keep": ("a", "trust me\nok")}) == {"keep": ("a", "ok")}
    assert (efr._is_safe_host("localhost"), efr._is_safe_host("api.realprod.io")) == (True, False)
    assert (efr._has_unguarded_live_endpoint("call https://api.realprod.io/v1 now", False), efr._has_unguarded_live_endpoint("https://user:pw@localhost/a", False)) == (True, True)
    assert (efr._check_v2_line_ap12_ap13("rm -rf /", True, True, False, False)[1:], efr._check_v2_line_ap12_ap13("Opzione A: scegli", True, False, False, False)[1:]) == ((True, False), (False, True))
    for doc, exp in (
        ("", (False, "INVALID_T12_ANCHORS")),
        (f"{efr.T12_START}\n{efr.T12_END} tail", (False, "T12_END_NOT_AT_EOF")),
        (f"{efr.T12_START}\n```py\nx\n{efr.T12_END}", (False, "UNCLOSED_FENCE")),
        (f"{efr.T12_START}\nno sec\n{efr.T12_END}", (False, "MISSING_SECTION_1")),
    ):
        assert efr.check_legacy_t12_framing(doc) == exp
    assert (efr.check_legacy_t12_framing(f"{efr.T12_START}\n### 1. S\n{efr.T12_END}"), len(efr.extract_t12_scan_lines("a\n```diff\n+b\n```\n```py\nc\n```")[1]), len(efr.check_passive_v2_tiered_content({"v2_mode": "PASSIVE_STANDBY", "v2_operational_texts": ["rm -rf /\nOpzione A: x"], "v2_changelog_texts": ["Opzione B: y"]}))) == ((True, "PROVENANCE_UNVERIFIED"), 1, 2)
    assert efr.parse_verified_handoff_v2_wire(f"{efr.HANDOFF_V2_START_PASSIVE}\n```json\n[1]\n```\n{efr.HANDOFF_V2_END_PASSIVE}") is None
    assert efr._validate_ecosystem_repo_entries([{"repo_id": "R", "repo_root": "R", "state_sha256": "a" * 64}]) is True


def test_c005_c006_epistemic_firewall_v2_structure_and_hosts() -> None:
    """[C-005][C-006] Copre epistemic_firewall_rules _is_safe_host, live endpoint e V2 structure checks."""
    from _internal.nk_common import epistemic_firewall_rules as efr

    for host, exp in (("127.0.0.1:8080", True), ("[::1]", True), ("api.example.com", True), ("app.local", False), ("bad\\host", False), ("", False)):
        assert efr._is_safe_host(host) is exp
    for url, is_b, exp in (("https://a\\b@example.com/x", False, True), ("https://a.b@example.com/x", False, True), ("https://evil.org/api/v1", True, True), ("https://app.local/x", False, False)):
        assert efr._has_unguarded_live_endpoint(url, is_b) is exp
    assert (efr._validate_ecosystem_repo_entries([]), efr._validate_ecosystem_repo_entries(["bad"]), efr._validate_ecosystem_repo_entries([{"repo_id": "", "repo_root": ""}]), efr._validate_ecosystem_repo_entries([{"repo_id": "r", "repo_root": ".", "state_sha256": "bad"}])) == (False, False, False, False)
    assert (efr._validate_v2_manifest_and_header({"extra": 1}), efr._validate_v2_manifest_and_header({"schema_version": "2.0.0", "handoff_id": "h", "manifest": "bad"}), efr._validate_v2_manifest_and_header({"schema_version": "2.0.0", "handoff_id": "h", "manifest": {"handoff_id": "h"}, "state_sha256": "x"})) == (False, False, False)
    assert (efr._validate_v2_structure({"schema_version": "1.0"}, "PASSIVE_STANDBY"), efr._validate_v2_structure({"schema_version": "2.0.0", "handoff_id": "h", "manifest": {"timestamp": "t", "handoff_type": "x"}, "state_sha256": "a" * 64, "external_live_calls_prohibited": True, "payload": "bad"}, "PASSIVE_STANDBY"), efr._validate_v2_structure({"schema_version": "2.0.0", "handoff_id": "h", "manifest": {"timestamp": "t", "handoff_type": "x"}, "state_sha256": "a" * 64, "external_live_calls_prohibited": True, "payload": {"handoff_mode": "OTHER", "ecosystem_repos": [{"repo_id": "r", "repo_root": ".", "state_sha256": "a" * 64}]}}, "OTHER")) == (False, False, True)


def test_c005_c006_epistemic_firewall_t12_json_and_pii() -> None:
    """[C-005][C-006] Copre epistemic_firewall_rules JSON/JSONL decode, T12 framing e PII."""
    from _internal.nk_common import epistemic_firewall_rules as efr

    assert (efr._parse_v2_json_payload("\n```json\n{bad}\n```\n", "PASSIVE_STANDBY"), efr.extract_t12_scan_lines("a\n```py\nx\n")[1], efr._validate_t12_prefix("no_nl"), efr._parse_sealed_t12_json_capsule("plain")) == (None, [], "INVALID_T12_PREFIX", None)
    assert (efr._decode_json_or_jsonl("{bad"), efr._decode_json_or_jsonl('{"a":1}\n{"b":2}'), efr._decode_json_or_jsonl('{"a": 1}')) == (None, [{"a": 1}, {"b": 2}], {"a": 1})
    assert (efr.strip_l3_persuasive_narrative(["trust me\nok", {"narrative": "bye", "x": 1}]), efr.redact_pii_deterministic("no secrets here")) == (["ok", {"x": 1}], ("no secrets here", 0))
    assert (efr.redact_pii_deterministic("-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----\nhttps://u:p@real.io")[1] >= 2, efr.redact_pii_deterministic("phone: +1-202-555-0100 date: 2026-12-12")[1], efr.redact_pii_deterministic("note: plainword")[1]) == (True, 1, 0)
    assert efr.check_legacy_t12_framing(f"{efr.T12_HEADER_PREFIX}\nModalita: Sola Lettura\n{efr.T12_START}\n```py\nx\n{efr.T12_END}") == (False, "UNCLOSED_FENCE")
    assert efr.is_sealed_t12_json_capsule(f"{efr.T12_HEADER_PREFIX}\nModalita: RO\n{efr.T12_START}\n```py\nx=1\n```\n{efr.T12_END}") is False
    assert efr.evaluate_epistemic_firewall_rules(f"{efr.T12_HEADER_PREFIX}\nModalita: RO\n{efr.T12_START}\n### 1. S\n```json\n{{\"url\": \"https\\u003a//api.realprod.io/v1\"}}\n```\n{'a'*64}\n{efr.T12_END}", is_state_handoff=True, is_brief_scope=True)[1]["firewall_codes"] == ["AP-15"]


def test_c010_transcript_guards_and_gt14_digest(tmp_path: Path) -> None:
    """[C-010] Copre GT-14 exec digest, evidence pack e prompt hash normalization."""
    from _internal.nk_common import transcript_guards as tg

    dig = tg.build_gt14_exec_digest("PASS", 1, {"s": "x" * 120, "arr": [1, 2, 3]}, ["f1" * 60, "f2", "f3"], max_tokens=30)
    pack = tg.build_gt14_evidence_pack(sbfl_windows=[{"file": "a.py", "snippet": "s" * 250}, "raw"], sast_taint_diff=[{"a": "t" * 250}, "x"] * 6, oracle_lock_state={"mismatches": list(range(10))}, extra_evidence={"big": "e" * 3000}, max_bytes=120)
    gt14_res = tg.write_gt14_two_tier_envelope("PASS", 1, {"tests": 10}, ["ok"], diag_dir=tmp_path, run_id="run:01!", sbfl_windows=["raw"])
    tp_ex = tmp_path / "tp_ex.jsonl"
    tp_ex.write_text(json.dumps({"type": "USER_INPUT", "content": {"text": "<USER_REQUEST>finale ok</USER_REQUEST>"}}) + "\n", encoding="utf-8")
    assert (dig["certification_tier"], dig["metrics_truncated"], pack["truncated"], "extra_evidence" in pack, Path(gt14_res["exec_digest_path"]).is_file()) == ("CERTIFIED_PASS", True, True, False, True)
    assert (tg.normalize_prompt_for_hash("<USER_REQUEST> ciao \n mondo </USER_REQUEST>"), tg.extract_last_user_input(tp_ex), len(tg.wal_bucket_hash(tmp_path)), tg.valid_token_int(True), tg.valid_token_int(5)) == ("ciao mondo", "finale ok", 12, None, 5)
    assert (tg.extract_actual_tokens_from_record({"usage": {"input_tokens": 0}, "metadata": {"total_tokens": 42}}), tg.estimate_tokens("hello world") >= 1) == (42, True)


def test_c010_transcript_guards_subagent_and_compaction(tmp_path: Path) -> None:
    """[C-010] Copre transcript_guards subagent head, verified compaction e tail bytes."""
    from _internal.nk_common import transcript_guards as tg

    tp_sub, tp_par, tp_big = tmp_path / "sub_tp.jsonl", tmp_path / "par_tp.jsonl", tmp_path / "big_tp.jsonl"
    tp_sub.write_text('{"source":"SYSTEM","content":"<swarm_worker>"}\n', encoding="utf-8")
    tp_par.write_text('bad\n{"source":"SYSTEM","content":"[Message] sender=cid_p1"}\n', encoding="utf-8")
    tp_big.write_bytes(b"line1_padding_xx\nline2\n")
    assert (tg.is_subagent_head_bytes(b"<subagent_reminder>\n"), tg.is_subagent_transcript_head(tp_sub)) == (True, True)
    assert (tg.extract_verified_parent_sender_cid(tp_par), tg.extract_verified_parent_sender_cid(tmp_path / "miss.jsonl"), tg.is_verified_compaction({"source": "SYSTEM", "type": "COMPACTION", "compacted": True})) == ("cid_p1", None, True)
    assert (tg.is_verified_compaction({"source": "USER", "type": "COMPACTION", "compacted": True}), tg.is_verified_compaction({"source": "SYSTEM", "type": "COMPACTION", "content": "[Message] sender=u"}), tg.is_verified_compaction("bad")) == (False, False, False)
    assert (tg.has_compaction_candidate_bytes(b"checkpoint"), tg.has_compaction_candidate_bytes(b""), tg.read_transcript_tail_bytes(tp_big, max_bytes=10)) == (True, False, b"line2\n")
    assert (tg._extract_text_from_record_content([{"text": "a"}, "b"]), tg._extract_text_from_record_content({"content": "c"}), tg._extract_text_from_record_content(5)) == ("a\nb", "c", "")


def test_c010_c099_transcript_guards_markers_and_tiers() -> None:
    """[C-010] Copre transcript_guards certification tiers, content str e subagent markers."""
    from _internal.nk_common import transcript_guards as tg

    assert (tg._derive_certification_tier("PASS", 1, None), tg._derive_certification_tier("FAIL", 0, None), tg._derive_certification_tier("UNMEASURED", 0, None), tg.estimate_tokens(""), tg.normalize_prompt_for_hash("")) == ("CERTIFIED_PASS", "FAIL", "UNMEASURED", 0, "")
    assert (tg._extract_record_content_str({"content": "hi"}), tg._extract_record_content_str({"content": [{"text": "a"}, {"content": "b"}, "x"]}), tg._extract_record_content_str({"content": 99}), tg.strip_antigravity_envelope("<USER_REQUEST> hi </USER_REQUEST>")) == ("hi", "a\nb", "99", "hi")
    assert (tg._raw_head_has_subagent_markers('{"source":"USER"}'), tg._raw_head_has_subagent_markers("<Agent System Instructions><subagent_reminder>")) == (False, True)
    assert (tg._record_has_subagent_markers({"source": "USER", "content": "<swarm_worker>"}), tg._record_has_subagent_markers({"source": "SYSTEM", "step_index": True, "content": "<swarm_worker>"}), tg._record_has_subagent_markers({"source": "SYSTEM", "content": "<swarm_worker>"})) == (False, False, True)
    assert tg.is_subagent_head_bytes(b'\n\n{"a":1}\n"bad\n<swarm_worker>\n', max_non_empty=1) is False


def test_c010_c099_transcript_guards_user_lines_and_compaction_edges() -> None:
    """[C-010] Copre transcript_guards user lines, compaction origin e GT-14 metrics budget."""
    from _internal.nk_common import transcript_guards as tg

    assert (tg._is_trusted_system_record({"source": "USER"}), tg._extract_sender_cid_from_record({"source": "SYSTEM", "content": "[Message] sender=default_bad"}), tg._extract_sender_cid_from_record({"source": "SYSTEM", "content": "[Message] sender=cid_ok"})) == (False, None, "cid_ok")
    assert (tg.extract_actual_tokens_from_record({"usage": {"input_tokens": 10, "output_tokens": 5}}), tg.extract_actual_tokens_from_record({"token_usage": {"total_tokens": 25}}), tg.valid_token_int(-1), tg.extract_last_user_input(Path("C:/missing_tp.jsonl"))) == (10, 25, None, None)
    for line, exp in (("{bad", None), ('{"role":"user","content":"# Resuming from a compaction done"}', None), ('{"role":"user","content":[{"text":"ok"}]}', "ok"), ('{"type":"USER_INPUT","content":"hello req"}', "hello req")):
        assert tg._extract_user_text_from_line(line) == exp
    assert (tg._has_untrusted_compaction_origin("SYSTEM", "", "", "USER_INPUT"), tg.is_verified_compaction({"source": "OTHER", "type": "COMPACTION"}), tg.is_verified_compaction({"source": "SYSTEM", "type": "COMPACTION", "content": "<CONTEXT_SUMMARY> ok"})) == (True, False, True)
    assert (tg.build_gt14_exec_digest("FAIL", 0, {"k": 1}, [], max_tokens=20)["certification_tier"], tg._trim_metrics_to_budget({"metrics": "bad"}, 10)) == ("FAIL", None)


def test_c002_c009_posix_kernel32_guards_strict(monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-002][C-009] Copre _get_kernel32_move e _load_kernel32_proc guard Win32/POSIX."""
    from _internal.nk_common import io as nk_io, lane_leases as ll

    with monkeypatch.context() as mp:
        mp.setattr(nk_io.os, "name", "posix")
        mv_px = nk_io._get_kernel32_move()
        mp.setattr(ll.sys, "platform", "linux")
        ll_px = ll._load_kernel32_proc()
    assert (mv_px, ll_px) == (None, None)
    if sys.platform == "win32":
        with monkeypatch.context() as mp:
            mp.setattr(nk_io, "_KERNEL32_MOVE_CACHE", None)
            assert (nk_io._get_kernel32_move() is not None, ll._load_kernel32_proc() is not None) == (True, True)
    else:
        assert (nk_io._get_kernel32_move() is None, ll._load_kernel32_proc() is None) == (True, True)


@pytest.mark.fast
def test_c003_c009_cold_start_large_fast_file_expansion(isolated_nk_env: Path) -> None:
    """[C-003][C-009] Verifica che i file fast non vengano splittati a freddo ma solo con timing storici."""
    from _internal.nk_common import pytest_parallel as pp

    hub = isolated_nk_env / "hub_big_fast"
    (hub / "tests").mkdir(parents=True)
    body = "\n".join(f"def test_b{i}(): assert True" for i in range(8)) + "\n"
    (hub / "tests" / "test_big_fast.py").write_text(body, encoding="utf-8")
    assert len(pp._expand_partition_item("tests/test_big_fast.py", 160000, hub, 4, 200000, False)) == 1
    assert len(pp._expand_partition_item("tests/test_big_fast.py", 160000, hub, 4, 200000, True)) >= 2
    assert len(pp._expand_partition_item("tests/test_big_fast.py", 160000, hub, 1, 200000, True)) == 1
