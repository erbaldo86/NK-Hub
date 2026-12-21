# -*- coding: utf-8 -*-
"""Test E2E Fast WS-2: External Polyglot, Canary TIER_C, Scaffolder, FE Cache e Repo Mapper."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from _internal import ast_repo_mapper as arm
from _internal import dast_sandbox_runner as dast_pkg
from _internal import external_project_scaffolder as eps
from _internal.ast_repo_mapper import generator as arm_gen
from _internal.ast_repo_mapper.symbol_extractor import PolyglotExtractor
from _internal.dast_sandbox_runner import project_profile as dast_pp, staging_overlay as dast_so
from _internal.nk_common import command_ledger as cl_mod, io as nk_io, isolated_test_runner as itr, pytest_parallel as pp, session_grant_store as sgs
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_sovereign_mcp import token_broker as tb
from _internal.quality_baseline_manager import benchmark_runner as qbm_br
from _internal.rsi_convergence_engine import gt14_probes
from _internal.win32_2pc_engine import canary_preswap as cp, governance_auth as gov_auth, promoter as prom, tier_classifier as tc
from _internal.win32_2pc_engine.tensor_session_guard import resolve_slot_path_for_2pc
from tests.fakes.sovereign_fakes import FakeProcessBus, FakeSubprocessResult

pytestmark = [pytest.mark.fast, pytest.mark.grid_g3]

_WS2_KEY_BYTES: bytes = b"ws2_secret_key_material_0123456789"


def _make_ext_poly_app(tmp_path: Path, name: str = "ext_poly_app") -> Path:
    ext = tmp_path / name
    for d in ("packages/ui", "tests", "src", "backend"):
        (ext / d).mkdir(parents=True)
    (ext / "nk_project.json").write_text('{"schema_version":1,"name":"ext","template":"python"}', encoding="utf-8")
    (ext / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (ext / "tests" / "test_ok.py").write_text("def test_ok() -> None:\n    assert True\n", encoding="utf-8")
    return ext


@pytest.fixture(scope="module")
def ws2_scaffold_tpl(tmp_path_factory: pytest.TempPathFactory) -> Dict[str, Path]:
    """Genera una sola volta per modulo i template ExternalProjectScaffolder python/node-ts/fullstack."""
    base = tmp_path_factory.mktemp("ws2_tpl")
    out: Dict[str, Path] = {}
    for tpl in ("python", "node-ts", "fullstack"):
        dst = base / f"tpl_{tpl}"
        eps.ExternalProjectScaffolder(f"Tpl_{tpl}", dst, template=tpl).scaffold()
        out[tpl] = dst
    return out


def _sync_ws2_isolated_hmac_keys(ex06_root: Path | None = None) -> Path:
    key_p = Path(os.environ["NK_SESSION_GRANT_HMAC_KEY_PATH"])
    for env_k in ("NK_SESSION_GRANT_HMAC_KEY_PATH", "NK_REPORT_SIGNING_HMAC_KEY_PATH", "NK_COMMIT_TRAIN_HMAC_KEY_PATH", "NK_TENSOR_RSI_HMAC_KEY_PATH"):
        Path(os.environ[env_k]).write_bytes(_WS2_KEY_BYTES)
    if ex06_root is not None:
        gk = ex06_root / "governance_hmac.key"
        gk.parent.mkdir(parents=True, exist_ok=True)
        gk.write_bytes(_WS2_KEY_BYTES)
    return key_p


def test_external_tier_c_canary_and_classification(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica classificazione EXTERNAL_APP, canary TIER_C nativo (syntax + smoke) e bytecode purge."""
    ext = _make_ext_poly_app(tmp_path)
    assert tc.classify_repo_role(ext) == "EXTERNAL_APP"
    assert cp._compute_required_verifiers(ext) == tuple()
    assert all(tc._classify_ext_app_path(r) == "TIER_A" for r in ("packages/a/x.ts", "apps/web/p.tsx", "web/i.ts", "client/c.ts", "server/s.ts", "shared/t.ts", "styles/a.css", "hooks/u.ts", "types/d.ts", "utils/h.ts"))
    assert all(tc._classify_ext_app_path(r) == "TIER_C" for r in ("nk_project.json", "alembic.ini", "migrations/001_init.py"))

    valid_entries = (
        (ext, "nk_project.json", ext / "nk_project.json", b'{"schema_version": 1}\n', "0" * 64),
        (ext, "pyproject.toml", ext / "pyproject.toml", b'[project]\nname = "ext"\n', "0" * 64),
        (ext, "alembic.ini", ext / "alembic.ini", b"[alembic]\nscript_location = migrations\n", "0" * 64),
        (ext, "migrations/001.py", ext / "migrations" / "001.py", b"def upgrade() -> None:\n    pass\n", "0" * 64),
        (ext, ".env.example", ext / ".env.example", b"# sample\nPORT=8000\n", "0" * 64),
        (ext, "deploy/app.yaml", ext / "deploy" / "app.yaml", b"service: web\nport: 8000\n", "0" * 64),
        (ext, "Dockerfile", ext / "Dockerfile", b"FROM python:3.12-slim\nWORKDIR /app\n", "0" * 64),
        (ext, "prisma/schema.prisma", ext / "prisma" / "schema.prisma", b"model User {\n  id Int @id\n}\n", "0" * 64),
    )
    bus = FakeProcessBus(default_result=FakeSubprocessResult(returncode=0, stdout="1 test collected\n", stderr=""))
    monkeypatch.setattr(subprocess, "run", bus)
    cp.run_golden_core_preswap_canary(ext, valid_entries, is_tier_c=True)
    assert tb._verify_unoverlaid_verifier_integrity(ext, ext / ".staging", ["nk_project.json"]) is None

    for bad_rel, bad_bytes in (("bad.json", b"{broken"), ("bad.toml", b"[broken\n"), ("bad.py", b"def broken(:\n"), ("bad.ini", b"not_a_section\n"), (".env", b"BAD_LINE_NO_EQUALS\n"), ("bad.yaml", b"a:\n\tbad_tab: 1\n"), ("Dockerfile", b"RUN echo missing_from\n"), ("prisma/bad.prisma", b"model Broken {\n  id Int\n"), ("bad_utf8.txt", b"\xff\xfe")):
        with pytest.raises(RuntimeError):
            cp.run_external_tier_c_preswap_canary(ext, ((ext, bad_rel, ext / bad_rel, bad_bytes, "0" * 64),))

    bus.calls.clear()
    bus._queue.append(FakeSubprocessResult(returncode=2, stdout="", stderr="ModuleNotFoundError: nonexistent_pkg_ws2"))
    with pytest.raises(RuntimeError, match="pytest --collect-only"):
        cp.run_external_tier_c_preswap_canary(ext, ((ext, "tests/test_bad.py", ext / "tests" / "test_bad.py", b"from nonexistent_pkg_ws2 import x\n", "0" * 64),))
    assert len(bus.calls) == 1

    (ext / "src" / "__pycache__").mkdir()
    (ext / "src" / "__pycache__" / "app.cpython-314.pyc").write_bytes(b"pyc")
    cp._purge_production_bytecode(ext)
    assert not (ext / "src" / "__pycache__").exists()


def test_external_tier_c_promotion_e2e(tmp_path: Path, isolated_ex06_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica promozione 2PC atomica TIER_C su EXTERNAL_APP con grant, slot firmato e canary post-swap."""
    key_p = _sync_ws2_isolated_hmac_keys(isolated_ex06_root)
    ext = _make_ext_poly_app(tmp_path, "ext_promo_app")
    stg_mig = ext / ".staging" / "migrations"
    stg_mig.mkdir(parents=True)
    (stg_mig / "001_init.py").write_text("REV = '001'\n", encoding="utf-8")
    stg_sha = nk_io.compute_staging_manifest_sha256(ext / ".staging", exclude_lanes=True)

    sgs.issue_session_grant(ext, "cid_ws2_tc", "a" * 64, "b" * 64, key_path=key_p, allowed_tier="TIER_ALL")
    slot_p = resolve_slot_path_for_2pc(ext)
    slot_p.parent.mkdir(parents=True, exist_ok=True)
    slot_body = {"conv_id": "cid_ws2_tc", "repo_hash12": repo_path_hash12(ext.resolve()), "accepted": True, "strict_verified": True, "staging_manifest_sha256": stg_sha, "issued_at": time.time() - 5.0, "expires_at": time.time() + 600.0}
    slot_body["hmac_sha256"] = hmac.new(_WS2_KEY_BYTES, nk_io.canonical_json_bytes(slot_body), hashlib.sha256).hexdigest()
    slot_p.write_text(json.dumps(slot_body), encoding="utf-8")
    dast_rep = cl_mod.sign_report_payload("dast", {"status": "PASS", "passed": True, "profile": "evaluator", "holdout_passed": True, "f_holdout": 0, "holdout_verification": {"executed": True, "passed": True}}, ext, stg_sha, key_path=key_p)
    gov_kp = gov_auth.ensure_governance_hmac_key(repo_root=ext)
    gov_tok = gov_auth.mint_bound_ephemeral_token("WS2 Ext TierC", "cid_ws2_tc", stg_sha, key_path=gov_kp, tier="TIER_C", repo_root=ext)

    bus = FakeProcessBus(default_result=FakeSubprocessResult(returncode=0, stdout="1 test collected\n", stderr=""))
    monkeypatch.setattr(subprocess, "run", bus)
    promo = prom.promote_staging_to_production(
        repo_root=ext, milestone="ws2_ext_tc", attested_tier_c=True, broker_conv_id="cid_ws2_tc",
        governance_override_reason="WS2 Ext TierC", governance_token=gov_tok, sandbox_report=dast_rep, cleanup_staging=True,
    )
    assert promo["status"] == "SUCCESS"
    assert (ext / "migrations" / "001_init.py").is_file()
    assert len(bus.calls) >= 1


def test_scaffolder_templates_and_no_empty_scripts_e2e(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Verifica template python/node-ts/fullstack, nk_project.json, baseline v4 e assenza scripts/ vuota."""
    for tpl, exp_bd, exp_fe in (("python", "src", None), ("node-ts", None, "."), ("fullstack", "backend/src", "frontend")):
        proj = tmp_path / f"proj_{tpl}"
        rc = eps.main(["--name", f"Demo_{tpl}", "--target", str(proj), "--template", tpl, "--json"])
        out_data = json.loads(capsys.readouterr().out)
        assert (rc, out_data["status"], not (proj / "scripts").exists()) == (0, "SUCCESS", True)
        cfg = json.loads((proj / "nk_project.json").read_text(encoding="utf-8"))
        assert (cfg["backend_dir"], cfg["frontend_dir"], cfg["template"]) == (exp_bd, exp_fe, tpl)
        bl = json.loads((proj / "nk_tracking" / "quality_baseline.json").read_text(encoding="utf-8"))
        assert (bl["schema_version"], bl["project_profile"], bl["unit_tests_total"]) == (4, "external_app", 0 if tpl == "node-ts" else 1)

    assert (tmp_path / "proj_python" / "src" / "core" / "__init__.py").is_file()
    assert (tmp_path / "proj_python" / "tests" / "test_ast_purity.py").is_file()
    assert (tmp_path / "proj_node-ts" / "src" / "index.ts").is_file()
    assert (tmp_path / "proj_node-ts" / "tsconfig.json").is_file()
    assert (tmp_path / "proj_fullstack" / "backend" / "tests" / "test_health.py").is_file()
    assert (tmp_path / "proj_fullstack" / "frontend" / "src" / "App.tsx").is_file()


def test_fullstack_coverage_and_gt14_probes_e2e(tmp_path: Path, ws2_scaffold_tpl: Dict[str, Path]) -> None:
    """Verifica coverage source polyglot, diff branch coverage e GT-14 probe invocation."""
    fs_proj = tmp_path / "fs_e2e"
    shutil.copytree(ws2_scaffold_tpl["fullstack"], fs_proj)
    (fs_proj / "scripts").mkdir()
    (fs_proj / "backend" / "src" / "core" / "calc.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    assert pp.resolve_coverage_source(fs_proj) == "backend/src"

    no_cfg = tmp_path / "no_cfg_ext"
    (no_cfg / "scripts").mkdir(parents=True)
    (no_cfg / "src").mkdir(parents=True)
    (no_cfg / "src" / "mod.py").write_text("X = 1\n", encoding="utf-8")
    assert pp.resolve_coverage_source(no_cfg) == "src"

    cov_json = tmp_path / "cov.json"
    cov_json.write_text(json.dumps({
        "files": {str(fs_proj / "backend" / "src" / "core" / "calc.py"): {"summary": {"num_branches": 4, "covered_branches": 3}}},
        "totals": {"num_branches": 4, "covered_branches": 3},
    }), encoding="utf-8")
    diff_cov = itr.compute_diff_branch_coverage(cov_json, ["backend/src/core/calc.py"])
    assert (diff_cov["found"], diff_cov["diff_branch_coverage_pct"]) == (True, 75.0)

    bus = FakeProcessBus(default_result=FakeSubprocessResult(returncode=0, stdout="1 passed", stderr=""))
    fake_sp = SimpleNamespace(DEVNULL=-3, run=bus)
    gt14_probes._run_single_proc_pytest(fs_proj, ["backend/tests"], tmp_path / "bt", fake_sp, {"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}, fs_proj / "backend" / "tests", True)
    cmd_args = list(bus.calls[0]["cmd"])
    assert ("-p" in cmd_args, "pytest_cov" in cmd_args, "--cov=backend/src" in cmd_args) == (True, True, True)

    py_sast = tmp_path / "py_sast_ext"
    shutil.copytree(ws2_scaffold_tpl["python"], py_sast)
    assert qbm_br._measure_live_sast_violations(py_sast, set(), include_staging=False) == 0
    (py_sast / "src" / "bad.py").write_text('eval("1")\n', encoding="utf-8")
    assert (qbm_br._measure_live_sast_violations(py_sast, set(), include_staging=False) or 0) >= 1

    ts_sast = tmp_path / "ts_sast_ext"
    shutil.copytree(ws2_scaffold_tpl["node-ts"], ts_sast)
    assert qbm_br._measure_live_sast_violations(ts_sast, set(), include_staging=False) is None


def test_fe_cache_pnpm_and_polyglot_repo_map_e2e(tmp_path: Path, ws2_scaffold_tpl: Dict[str, Path]) -> None:
    """Verifica DAST FE cache pnpm, CLI flags, PolyglotExtractor TS/SQL/Prisma e AST Repo Mapper su lane."""
    fs_proj = tmp_path / "fs_rm"
    shutil.copytree(ws2_scaffold_tpl["fullstack"], fs_proj)
    prof = dast_pp.detect_project_profile(fs_proj)
    assert prof["is_dual"] is True

    pnpm_proj = tmp_path / "pnpm_app"
    (pnpm_proj / "web").mkdir(parents=True)
    (pnpm_proj / "web" / "package.json").write_text(json.dumps({"scripts": {"test": "vitest"}}), encoding="utf-8")
    (pnpm_proj / "web" / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
    assert dast_pp.resolve_frontend_dir(pnpm_proj) == pnpm_proj / "web"

    cache_root = tmp_path / "fe_cache_root"
    seen_pm_cmds: List[List[str]] = []

    def _fake_pm_install(cmd: List[str], *, cwd: Path, env: Dict[str, str], timeout_sec: float) -> Any:
        _ = (env, timeout_sec)
        seen_pm_cmds.append(list(cmd))
        (cwd / "node_modules" / "vitest").mkdir(parents=True)
        (cwd / "node_modules" / "vitest" / "index.js").write_text("export default {};\n", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    dast_pp.populate_or_verify_fe_cache(pnpm_proj, run_sub_fn=_fake_pm_install, cache_root=cache_root)
    assert seen_pm_cmds[0][:3] == ["pnpm", "install", "--frozen-lockfile"]

    bus = FakeProcessBus(default_result=FakeSubprocessResult(returncode=0, stdout="ok", stderr=""))
    ev_res = dast_so.evaluate_frontend_test_suite(pnpm_proj, {}, 5.0, bus, use_external_cache=True, fe_cache_root=cache_root)
    assert (ev_res["passed"], list(bus.calls[0]["cmd"]), bus.calls[0]["kwargs"]["cwd"]) == (True, ["pnpm", "test"], pnpm_proj / "web")
    assert (dast_pkg._build_cli_parser().parse_args(["--fe-cmd", "pnpm test", "--no-external-cache"]).use_external_cache, str(fs_proj / "backend") in dast_pkg._compose_sandbox_pythonpath(fs_proj, [], fs_proj / "backend" / "tests" / "test_health.py", "builder", True)) == (False, True)

    ts_nodes = PolyglotExtractor.extract_symbols("src/api.ts", "export interface User { id: number; }\nexport type Role = 'admin';\nexport enum Status { OK }\nexport class Svc {\n  fetchUser(id: number): User {\n    return { id };\n  }\n}\n")
    sql_nodes = PolyglotExtractor.extract_symbols("migrations/001.sql", "CREATE TABLE users (id INT);\nCREATE VIEW active_users AS SELECT 1;\nCREATE FUNCTION fn_ok() RETURNS INT;\nCREATE INDEX idx_u ON users(id);\n")
    prisma_nodes = PolyglotExtractor.extract_symbols("prisma/schema.prisma", "datasource db {\n  provider = \"postgresql\"\n}\nmodel Account {\n  id Int @id\n}\nenum Kind {\n  A\n}\n")
    assert ({"User", "Role", "Status", "Svc", "fetchUser"}.issubset({n.name for n in ts_nodes}), {"users", "active_users", "fn_ok", "idx_u"}.issubset({n.name for n in sql_nodes}), {"db", "Account", "Kind"}.issubset({n.name for n in prisma_nodes})) == (True, True, True)

    (fs_proj / "frontend" / "src" / "Removed.tsx").write_text("export function RemovedPanel() { return 1; }\n", encoding="utf-8")
    lane_dir = fs_proj / ".staging" / "lanes" / "l_ws2" / "packages" / "core"
    lane_dir.mkdir(parents=True)
    (lane_dir / "helper.ts").write_text("export function laneHelperFn() { return 1; }\n", encoding="utf-8")
    (fs_proj / ".staging" / "lanes" / "l_ws2" / ".deleted_files.json").write_text(json.dumps(["frontend/src/Removed.tsx"]), encoding="utf-8")
    rmap = arm_gen.RepoMapGenerator.generate(fs_proj, arm.RepoMapConfig(max_tokens=2048, polyglot=True, cache_enabled=False, lane_id="l_ws2"))
    assert ("laneHelperFn" in rmap.content, "RemovedPanel" not in rmap.content, arm.query_symbol_subgraph("laneHelperFn", root_dir=fs_proj, lane_id="l_ws2")["found"], arm.query_symbol_subgraph("RemovedPanel", root_dir=fs_proj, lane_id="l_ws2")["found"]) == (True, True, True, False)


def test_w2_project_layout_and_nested_tier_rules(tmp_path: Path, ws2_scaffold_tpl: Dict[str, Path]) -> None:
    """Verifica ADR-0015 resolve_project_layout, nk_project.json traversal guard e TIER_C/TIER_B annidati."""
    from _internal.nk_common import nvme_base_cache as nbc, project_layout as pl
    from _internal.quality_baseline_manager import profile_bounds as pb

    fs_proj = tmp_path / "fs_layout"
    shutil.copytree(ws2_scaffold_tpl["fullstack"], fs_proj)
    ts_proj = tmp_path / "ts_layout"
    shutil.copytree(ws2_scaffold_tpl["node-ts"], ts_proj)
    (fs_proj / "nk_project.json").write_text('{"backend_dir":"../escape","frontend_dir":"frontend","template":"fullstack"}', encoding="utf-8")
    fs_lay, ts_lay = pl.resolve_project_layout(fs_proj), pl.resolve_project_layout(ts_proj)
    assert (fs_lay["backend_dir"], fs_lay["python_tests_dir"], fs_lay["has_frontend"]) == ("backend/src", "backend/tests", True)
    assert (ts_lay["python_tests_dir"], ts_lay["has_python_tests"], ts_lay["has_frontend"]) == (None, False, True)
    assert (pb.is_fe_only_external_app(None, str(ts_proj / "nk_tracking" / "quality_baseline.json")), {"backend", "docs"}.issubset(nbc._MIRROR_DIRS) and {"nk_project.json", "LICENSE"}.issubset(nbc._ROOT_FILES)) == (True, True)
    (fs_proj / "LICENSE").write_text("MIT\n", encoding="utf-8")
    lic_sb = tmp_path / "lic_sb"
    lic_sb.mkdir()
    dast_so._copy_allowed_root_files(fs_proj, fs_proj.resolve(), SimpleNamespace(sandbox_dir=lic_sb), copied_dirs=set(nbc._MIRROR_DIRS))  # type: ignore[arg-type]
    assert (lic_sb / "LICENSE").is_file()
    for rel_c in ("frontend/package.json", "backend/pyproject.toml", "backend/alembic.ini", "backend/prisma/schema.prisma", "packages/api/pnpm-lock.yaml"):
        assert tc._classify_ext_app_path(rel_c) == "TIER_C"
    assert tc._classify_ext_app_path("backend/tests/test_health.py") == "TIER_B"
    (fs_proj / "frontend" / "tsconfig.json").write_text('{"compilerOptions":{"plugins":[{"name":"evil"}]}}', encoding="utf-8")
    (fs_proj / "frontend" / "tsconfig.app.json").write_text('{"compilerOptions":{"plugins":[{"name":"evil"}]}}', encoding="utf-8")
    assert (tc._apply_ext_tsconfig_guard(fs_proj, None, "frontend/tsconfig.json", True, "TIER_A", False), tc._apply_ext_tsconfig_guard(fs_proj, None, "frontend/tsconfig.app.json", True, "TIER_A", False)) == ("TIER_C", "TIER_C")
    from _internal.quality_baseline_manager import cli as qbm_cli

    ts_bl = str(ts_proj / "nk_tracking" / "quality_baseline.json")
    ts_live = qbm_br.measure_live_pytest_metrics(ts_proj, no_cache=True)
    assert qbm_cli._execute_qbm_check_or_update(qbm_cli._build_cli_parser().parse_args(["check", "--check-only", "--live", "--file", ts_bl]), "check", ts_bl, ts_live, True, True)["verdict"] == "PASS"


@pytest.mark.integration
def test_w2_pnpm_symlinks_lockless_and_mapper_lane_cache(tmp_path: Path) -> None:
    """Verifica node_modules junction/reparse confinati/escape, no_lockfile, pruned walk e cache mapper per lane."""
    from _internal.ast_guard_validator import cli_helpers as ag_cli, polyglot_adapters as pa

    no_lock = tmp_path / "no_lock_app"
    (no_lock / "src").mkdir(parents=True)
    (no_lock / "package.json").write_text('{"name":"nolock","scripts":{"test":"vitest"}}', encoding="utf-8")
    (no_lock / "node_modules" / "pkg").mkdir(parents=True)
    (no_lock / "node_modules" / "pkg" / "bad.ts").write_text("eval('x');\n", encoding="utf-8")
    (no_lock / "src" / "app.ts").write_text("export const x = 1;\n", encoding="utf-8")
    assert (dast_pp.populate_or_verify_fe_cache(no_lock, cache_root=tmp_path / "fc")["reason"], ag_cli._collect_frontend_candidates(no_lock)) == ("no_lockfile", [no_lock / "src" / "app.ts"])

    pnpm_ws = tmp_path / "pnpm_sym"
    nm_root = pnpm_ws / "node_modules"
    eslint_bin = "eslint.cmd" if os.name == "nt" else "eslint"
    real_pkg = nm_root / ".pnpm" / "eslint@9" / "node_modules" / "eslint" / "bin"
    real_pkg.mkdir(parents=True)
    (real_pkg / eslint_bin).write_text("@echo off\n", encoding="utf-8")
    (nm_root / ".bin").mkdir()
    (nm_root / ".bin" / eslint_bin).write_text("@echo off\n", encoding="utf-8")
    link_dir = nm_root / "eslint-link"
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link_dir), str(real_pkg.parent)], check=True, capture_output=True)
    else:
        link_dir.symlink_to(real_pkg.parent)
    assert (len(dast_pp.compute_nm_manifest_sha256(nm_root)) == 64, bool(pa.resolve_adapter_binary("eslint", pnpm_ws))) == (True, True)
    dst_nm = tmp_path / "copied_nm"
    dast_so._copy_node_modules_isolated(nm_root, dst_nm)
    assert (dst_nm / "eslint-link" / "bin" / eslint_bin).is_file()

    (tmp_path / "outside_dir").mkdir()
    (tmp_path / "outside_dir" / "evil.cmd").write_text("evil\n", encoding="utf-8")
    esc_ws = tmp_path / "esc_ws"
    (esc_ws / "node_modules").mkdir(parents=True)
    esc_link = esc_ws / "node_modules" / "evil_link"
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(esc_link), str(tmp_path / "outside_dir")], check=True, capture_output=True)
    else:
        esc_link.symlink_to(tmp_path / "outside_dir")
    with pytest.raises(OSError):
        dast_pp.compute_nm_manifest_sha256(esc_ws / "node_modules")

    p_lane_a = arm.AtomicCacheManager.get_default_cache_path(pnpm_ws, lane_id="lane_a")
    p_lane_b = arm.AtomicCacheManager.get_default_cache_path(pnpm_ws, lane_id="lane_b")
    assert (p_lane_a != p_lane_b, ".next" in arm.DEFAULT_EXCLUDED_DIRS, "prisma" in arm_gen._STAGING_OVERLAY_SUBDIRS) == (True, True, True)


def test_r0_security_templates_idor_contracts_g3() -> None:
    """[R0][G3] Contratti build_idor_scaffold_files per python/node-ts/fullstack e fail-closed validation."""
    from _internal.external_project_scaffolder import security_templates as st

    py_f = st.build_idor_scaffold_files("python", "multi_tenant")
    ts_f = st.build_idor_scaffold_files("node-ts", "multi_user_rbac")
    fs_f = st.build_idor_scaffold_files("fullstack", "")
    assert ("src/auth/access_guard.py" in py_f, "tests/test_idor_isolation.py" in py_f) == (True, True)
    assert ("src/auth/accessGuard.ts" in ts_f, "tests/idor_isolation.test.ts" in ts_f) == (True, True)
    assert ("backend/src/auth/access_guard.py" in fs_f, "multi_user_rbac" in fs_f["backend/src/auth/access_guard.py"]) == (True, True)
    assert st.build_idor_scaffold_files("python", "single_user_local") == {}
    assert pytest.raises(ValueError, st.build_idor_scaffold_files, "unknown_tpl", "multi_tenant") is not None
    assert pytest.raises(ValueError, st.build_idor_scaffold_files, "python", "bad_iso") is not None


def test_r0_scaffolder_ux_mode_and_meta_contracts_g3(tmp_path: Path) -> None:
    """[R0][G3] Contratti _normalize_ux_mode, _build_project_meta_fields e scaffold(dry_run) sotto Grid G3."""
    from _internal.external_project_scaffolder import templates as tpl

    assert (eps._normalize_ux_mode(None), eps._normalize_ux_mode(""), eps._normalize_ux_mode("PRO")) == ("vibe", "vibe", "pro")
    assert pytest.raises(ValueError, eps._normalize_ux_mode, "invalid_ux") is not None

    meta = tpl._build_project_meta_fields("", "", {"mandatory_ids": ["R-1"]})
    assert (meta["schema_version"], meta["data_isolation"], meta["ux_mode"], meta["intake_spec"]) == (2, "multi_user_rbac", "vibe", {"mandatory_ids": ["R-1"]})

    dry_dir = tmp_path / "g3_dry_missing"
    eps.ExternalProjectScaffolder("g3_dry", dry_dir, template="python", dry_run=True).scaffold()
    assert dry_dir.exists() is False

    res = eps.ExternalProjectScaffolder(
        "g3_sec", tmp_path / "g3_sec", template="python", with_idor_guard=True,
        data_isolation="multi_tenant", ux_mode="pro", intake_spec={"k": 1},
    ).scaffold()
    proj_meta = json.loads((tmp_path / "g3_sec" / "nk_project.json").read_text(encoding="utf-8"))
    assert (res["status"], "src/auth/access_guard.py" in res["created_files"], proj_meta["ux_mode"], proj_meta["data_isolation"], proj_meta["intake_spec"]) == ("SUCCESS", True, "pro", "multi_tenant", {"k": 1})


def test_r0_bootstrap_scaffold_external_argv_forwarding_g3(monkeypatch: pytest.MonkeyPatch) -> None:
    """[R0][G3] Verifica _maybe_run_scaffold_external in nk_session_bootstrap (omesso vs valorizzato)."""
    from tests.conftest import load_nk_script_module

    boot_mod = load_nk_script_module("nk_session_bootstrap")
    captured: List[List[str]] = []

    def _fake_scaff_main(argv: List[str] | None = None) -> int:
        captured.append(list(argv or []))
        return 0

    monkeypatch.setattr(eps, "main", _fake_scaff_main)
    parser = boot_mod._build_bootstrap_parser()
    r_skip = boot_mod._maybe_run_scaffold_external(SimpleNamespace(scaffold_external=False, name=None), parser)
    r_min = boot_mod._maybe_run_scaffold_external(
        SimpleNamespace(
            scaffold_external=True, name="AppA", target=None, template=None,
            data_isolation=None, ux_mode=None, retrofit=False, dry_run=False,
            force=False, with_idor_guard=False, json=False,
        ),
        parser,
    )
    r_full = boot_mod._maybe_run_scaffold_external(
        SimpleNamespace(
            scaffold_external=True, name="AppB", target="out_dir", template="fullstack-py-next",
            data_isolation="tenant", ux_mode="vibe", retrofit=False, dry_run=False,
            force=False, with_idor_guard=True, json=True,
        ),
        parser,
    )
    exp_full = [
        "--name", "AppB", "--target", "out_dir", "--template", "fullstack-py-next",
        "--data-isolation", "tenant", "--ux-mode", "vibe", "--with-idor-guard", "--json",
    ]
    assert (r_skip, r_min, r_full, captured[0] == ["--name", "AppA"], captured[1] == exp_full) == (None, 0, 0, True, True)
