# -*- coding: utf-8 -*-
"""Domain suite: NK-Verify CLI specs, code-shape SARIF gates, CI checks, and stdlib isolation."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.nk_verify_engine.sarif_normalizer import deduplicate_findings


def _make_heavy_python_source(extra_lines: int = 0) -> str:
    complex_head = (
        "def heavy_fn(a: int, b: int, c: int, d: int, e: int) -> int:\n"
        "    total = 0\n"
        "    for i in range(a):\n"
        "        if i > b:\n"
        "            for j in range(c):\n"
        "                if j > d:\n"
        "                    if (i + j) > e and i > 0 or j < 0:\n"
        "                        total += 1\n"
        "                    else:\n"
        "                        total -= 1\n"
        "    return total\n"
    )
    tail = "".join(f"CONST_{i} = {i}\n" for i in range(750 + extra_lines))
    return complex_head + tail


@pytest.mark.fast
def test_build_cli_specs_ruff_uses_preset_fallback(tmp_path: Path) -> None:
    from _internal.nk_verify_engine.sarif_normalizer import (
        _build_cli_specs,
        _resolve_ruff_config_path,
    )

    py_file = tmp_path / "app.py"
    py_file.write_text("VALUE = 1\n", encoding="utf-8")
    specs, _, _ = _build_cli_specs(tmp_path, None, [py_file])
    cmd = specs["ruff"]
    assert cmd is not None
    assert {"--ignore", "E501,S603", "--select"}.isdisjoint(cmd)
    assert {"--output-format", "json", "--exclude", "--config", "--extend-select"} <= set(cmd)
    preset_cfg = Path(cmd[cmd.index("--config") + 1])
    assert preset_cfg.name == "ruff_nk_v3.toml"
    assert preset_cfg.is_file()
    assert _resolve_ruff_config_path(tmp_path) == preset_cfg


@pytest.mark.fast
def test_build_cli_specs_ruff_prefers_local_ruff_toml(tmp_path: Path) -> None:
    from _internal.nk_verify_engine.sarif_normalizer import (
        _build_cli_specs,
        _resolve_ruff_config_path,
    )

    py_file = tmp_path / "app.py"
    py_file.write_text("VALUE = 1\n", encoding="utf-8")
    local_cfg = tmp_path / "ruff.toml"
    local_cfg.write_text("line-length = 100\n", encoding="utf-8")
    specs, _, _ = _build_cli_specs(tmp_path, None, [py_file])
    cmd = specs["ruff"]
    assert cmd is not None
    assert "--config" in cmd
    assert Path(cmd[cmd.index("--config") + 1]) == local_cfg
    assert _resolve_ruff_config_path(tmp_path) == local_cfg


@pytest.mark.fast
def test_build_cli_specs_extend_select_and_gitleaks_boundaries(tmp_path: Path) -> None:
    from _internal.nk_verify_engine.sarif_normalizer import _build_cli_specs

    a_py, b_py = tmp_path / "a.py", tmp_path / "b.py"
    a_py.write_text("X = 1\n", encoding="utf-8")
    b_py.write_text("Y = 2\n", encoding="utf-8")

    specs_0, _, gl_f0 = _build_cli_specs(tmp_path, [], [])
    assert (specs_0["gitleaks"], gl_f0) == (None, set())

    specs_1, _, gl_f1 = _build_cli_specs(tmp_path, ["a.py"], [a_py])
    ruff_cmd = specs_1["ruff"] or []
    ext_rules = set(ruff_cmd[ruff_cmd.index("--extend-select") + 1].split(","))
    assert {"F821", "S102", "S301", "S307", "S501", "S602", "S608"} <= ext_rules
    assert {"--ignore", "E501,S603"}.isdisjoint(ruff_cmd)
    gl_1 = specs_1["gitleaks"] or []
    assert (gl_1[gl_1.index("--source") + 1], gl_f1) == (str(a_py.resolve()), None)

    specs_2, _, gl_f2 = _build_cli_specs(tmp_path, ["a.py", "b.py"], [a_py, b_py])
    gl_2 = specs_2["gitleaks"] or []
    assert (gl_2[gl_2.index("--source") + 1], gl_f2) == (".", {"a.py", "b.py"})

    specs_all, _, gl_all = _build_cli_specs(tmp_path, None, [a_py, b_py])
    gl_a = specs_all["gitleaks"] or []
    assert (gl_a[gl_a.index("--source") + 1], gl_all) == (".", None)


@pytest.mark.fast
def test_ast_guard_code_shape_flags_new_and_app_repo_violations(tmp_path: Path) -> None:
    from _internal.nk_verify_engine.sarif_normalizer import _run_ast_guard

    cp_root = tmp_path / "cp_repo"
    (cp_root / "scripts").mkdir(parents=True)
    (cp_root / "nk_genome").mkdir(parents=True)
    heavy = cp_root / "scripts" / "heavy.py"
    heavy.write_text(_make_heavy_python_source(), encoding="utf-8")

    st_new, f_new = _run_ast_guard(cp_root, [heavy])
    assert st_new == "FAIL"
    assert {"CS-MAX-LINES", "CS-MAX-COGC"} <= {f["rule_id"] for f in f_new}
    assert {f["tool"] for f in f_new} == {"ast_guard"}
    assert {f["severity"] for f in f_new} == {"HIGH"}

    app_root = tmp_path / "app_repo"
    (app_root / "nk_genome" / "configs").mkdir(parents=True)
    (app_root / "nk_project.json").write_text(
        '{"schema_version": 1, "name": "app_repo"}\n', encoding="utf-8"
    )
    (app_root / "nk_genome" / "configs" / "code_shape_policy.json").write_text(
        json.dumps(
            {
                "schema_version": "nk-code-shape-v4.0",
                "profiles": {"app-repo-fullstack": {"hard_file_cap_enforced": {"value": True}}},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    svc = app_root / "svc.py"
    svc_src = "for _i in range(1):\n    pass\n" + "".join(f"ITEM_{i} = {i}\n" for i in range(805))
    svc.write_text(svc_src, encoding="utf-8")
    st_app, f_app = _run_ast_guard(app_root, [svc])
    assert st_app == "FAIL"
    assert "CS-MAX-LINES" in {f["rule_id"] for f in f_app}


@pytest.mark.fast
def test_ast_guard_profile_app_repo_vs_control_plane_markers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _internal.nk_verify_engine import sarif_normalizer as sn

    def _non_decl(lines: int) -> str:
        return "for _i in range(1):\n    pass\n" + "".join(
            f"V_{i} = {i}\n" for i in range(lines - 2)
        )

    ext_root = tmp_path / "ext_app"
    for rel_d in ("nk_genome/configs", "scripts", "src/api"):
        (ext_root / rel_d).mkdir(parents=True)
    (ext_root / "nk_genome" / "configs" / "code_shape_policy.json").write_text(
        '{"schema_version": "nk-code-shape-v3.1", "profiles": {}}\n', encoding="utf-8"
    )
    (ext_root / "nk_project.json").write_text(
        json.dumps({"schema_version": 1, "name": "ext_app"}), encoding="utf-8"
    )
    router_py = ext_root / "src" / "api" / "routes.py"
    router_py.write_text(_non_decl(460), encoding="utf-8")
    assert sn._resolve_code_shape_profile(ext_root) == "app-repo-fullstack"
    # v4.0: app-repo-fullstack demotes file line caps to soft advisory.
    assert sn._run_ast_guard(ext_root, [router_py]) == ("PASS", [])

    cab_root = tmp_path / "cab_cp"
    cab_root.mkdir()
    (cab_root / ".cabina_control_plane").write_text("cp\n", encoding="utf-8")
    assert sn._resolve_code_shape_profile(cab_root) == "control-plane"
    ok_600 = cab_root / "svc.py"
    ok_600.write_text(_non_decl(600), encoding="utf-8")
    assert sn._run_ast_guard(cab_root, [ok_600]) == ("PASS", [])
    bad_760 = cab_root / "big.py"
    bad_760.write_text(_non_decl(760), encoding="utf-8")
    st_big, f_big = sn._run_ast_guard(cab_root, [bad_760])
    assert st_big == "FAIL" and "CS-MAX-LINES" in {f["rule_id"] for f in f_big}

    hub_like = tmp_path / "hub_cp"
    for rel_d in (".agents/skills", "scripts", "nk_genome"):
        (hub_like / rel_d).mkdir(parents=True)
    (hub_like / "nk_project.json").write_text(
        json.dumps({"schema_version": 1, "name": "stray"}), encoding="utf-8"
    )
    assert sn._resolve_code_shape_profile(hub_like) == "control-plane"

    monkeypatch.setattr(sn, "is_reparse_entry", lambda p: p.name == "nk_project.json")
    # RSI-1 fail-closed: reparse nk_project.json never escalates to control-plane.
    assert sn._resolve_code_shape_profile(ext_root) == "generic"


@pytest.mark.fast
def test_ast_guard_multi_fn_new_file_preserves_distinct_lines(tmp_path: Path) -> None:
    from _internal.nk_verify_engine.sarif_normalizer import _run_ast_guard

    cp_root = tmp_path / "cp_multi"
    (cp_root / "scripts").mkdir(parents=True)
    (cp_root / "nk_genome").mkdir(parents=True)
    fn_tpl = (
        "def {name}(a: int, b: int, c: int, d: int, e: int) -> int:\n"
        "    total = 0\n"
        "    for i in range(a):\n"
        "        if i > b:\n"
        "            for j in range(c):\n"
        "                if j > d:\n"
        "                    if (i + j) > e and i > 0 or j < 0:\n"
        "                        total += 1\n"
        "                    else:\n"
        "                        total -= 1\n"
        "    return total\n\n"
    )
    multi_py = cp_root / "scripts" / "multi_heavy.py"
    multi_py.write_text(
        fn_tpl.format(name="heavy_one") + fn_tpl.format(name="heavy_two"), encoding="utf-8"
    )
    st, findings = _run_ast_guard(cp_root, [multi_py])
    cogc_raw = [f for f in findings if f["rule_id"] == "CS-MAX-COGC"]
    assert st == "FAIL" and len(cogc_raw) == 2
    assert len({f["line"] for f in cogc_raw}) == 2
    deduped = deduplicate_findings(findings)
    cogc_dedup = [f for f in deduped if f["rule_id"] == "CS-MAX-COGC"]
    assert len(cogc_dedup) == 2 and len({f["line"] for f in cogc_dedup}) == 2


@pytest.mark.fast
def test_ast_guard_crlf_raw_disk_bytes_and_oserror_fallback(tmp_path: Path) -> None:
    from _internal.nk_verify_engine.sarif_normalizer import _run_ast_guard, _run_code_shape_guard

    cp_root = tmp_path / "cp_crlf"
    (cp_root / "scripts").mkdir(parents=True)
    (cp_root / "nk_genome").mkdir(parents=True)
    hdr = "for _i in range(1):\n    pass\n"
    lf_src = hdr + "".join(f"ITEM_{i:03d} = '{'a' * 44}'\n" for i in range(720))
    crlf_py = cp_root / "scripts" / "crlf_big.py"
    crlf_py.write_bytes(lf_src.replace("\n", "\r\n").encode("utf-8"))
    assert len(lf_src.encode("utf-8")) < 42000 < crlf_py.stat().st_size

    st, findings = _run_ast_guard(cp_root, [crlf_py])
    assert st == "FAIL"
    assert {f["rule_id"] for f in findings} == {"CS-MAX-BYTES"}

    fallback_f = _run_code_shape_guard(
        cp_root, [(cp_root / "scripts" / "missing_virtual.py", "", "a = 1; b = 2\n")]
    )
    assert any(f["rule_id"] == "QD-INDENT-GOLFING" for f in fallback_f)


@pytest.mark.fast
def test_ast_guard_code_shape_respects_baseline_and_flags_growth(tmp_path: Path) -> None:
    from _internal.nk_common.code_shape import generate_baseline
    from _internal.nk_verify_engine.sarif_normalizer import _run_ast_guard

    cp_root = tmp_path / "cp_base"
    (cp_root / "scripts").mkdir(parents=True)
    (cp_root / "nk_genome").mkdir(parents=True)
    heavy = cp_root / "scripts" / "heavy.py"
    heavy.write_text(_make_heavy_python_source(), encoding="utf-8")

    base_path = cp_root / "nk_tracking" / "arch_baseline.json"
    base_path.parent.mkdir(parents=True, exist_ok=True)
    base_doc = generate_baseline(cp_root, profile="control-plane", scan_dirs=("scripts",))
    base_path.write_text(json.dumps(base_doc, indent=2), encoding="utf-8")

    st_gf, f_gf = _run_ast_guard(cp_root, [heavy])
    assert st_gf == "PASS"
    assert f_gf == []

    heavy.write_text(_make_heavy_python_source(extra_lines=5), encoding="utf-8")
    st_reg, f_reg = _run_ast_guard(cp_root, [heavy])
    assert st_reg == "FAIL"
    assert ("ast_guard", "CS-MAX-LINES") in {(f["tool"], f["rule_id"]) for f in f_reg}


@pytest.mark.fast
def test_ast_guard_v31_app_without_policy_uses_custom_baseline(tmp_path: Path) -> None:
    from _internal.nk_common.code_shape import generate_baseline
    from _internal.nk_verify_engine.sarif_normalizer import _run_ast_guard

    app_root = tmp_path / "v31_app"
    (app_root / "src_app").mkdir(parents=True)
    (app_root / "nk_project.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "name": "v31_app",
                "code_shape": {
                    "schema_version": "nk-code-shape-v3.1",
                    "baseline": "code_shape_baseline.json",
                },
            }
        ),
        encoding="utf-8",
    )
    svc = app_root / "src_app" / "service.py"
    base_src = "for _i in range(1):\n    pass\n" + "".join(f"ITEM_{i} = {i}\n" for i in range(605))
    svc.write_text(base_src + "a = 1; b = 2\n", encoding="utf-8")

    st_init, f_init = _run_ast_guard(app_root, [svc])
    assert st_init == "FAIL" and "QD-INDENT-GOLFING" in {f["rule_id"] for f in f_init}

    bl_doc = generate_baseline(app_root, profile="app-repo-fullstack", scan_dirs=("src_app",))
    (app_root / "code_shape_baseline.json").write_text(json.dumps(bl_doc), encoding="utf-8")
    assert _run_ast_guard(app_root, [svc]) == ("PASS", [])

    svc.write_text(base_src + "a = 1; b = 2\nc = 3; d = 4\n", encoding="utf-8")
    st_reg, f_reg = _run_ast_guard(app_root, [svc])
    assert st_reg == "FAIL" and "QD-INDENT-GOLFING" in {f["rule_id"] for f in f_reg}


@pytest.mark.fast
def test_ruff_pin_installer_and_ci_gates_contract() -> None:
    req_txt = (HUB_ROOT / "nk_docs_and_setup" / "requirements.txt").read_text(encoding="utf-8")
    assert "ruff==0.17.8" in req_txt.splitlines()

    install_bytes = (HUB_ROOT / "nk_docs_and_setup" / "install.sh").read_bytes()
    assert b"\r\n" not in install_bytes
    pep668 = (
        '"import pydantic, psutil, pytest, pytest_cov, pytest_asyncio, fastapi, httpx" '
        ">/dev/null 2>&1 && command -v ruff >/dev/null 2>&1; then"
    )
    assert pep668 in install_bytes.decode("utf-8")

    ci_bytes = (HUB_ROOT / ".github" / "workflows" / "ci.yml").read_bytes()
    assert b"\r\n" not in ci_bytes
    verify_block = (
        ci_bytes.decode("utf-8").split("\n  verify:", 1)[1].split("\n  clean-room-install:", 1)[0]
    )
    assert "ruff check --config ruff.toml scripts tests" in verify_block
    assert "python -B -u scripts/_internal/nk_common/code_shape.py --check" in verify_block


@pytest.mark.integration
def test_sarif_normalizer_isolated_pure_stdlib_subprocess(tmp_path: Path) -> None:
    snippet = (
        "import sys\n"
        "from pathlib import Path\n"
        f"sys.path.insert(0, {str(HUB_ROOT / 'scripts')!r})\n"
        "from _internal.nk_verify_engine import sarif_normalizer as sn\n"
        f"root = Path({str(tmp_path)!r})\n"
        "cmd = sn._build_ruff_cmd(root, '.git')\n"
        "assert '--config' in cmd and '--extend-select' in cmd and '--ignore' not in cmd\n"
        "assert sn._run_code_shape_guard(root, []) == []\n"
        "assert 'pydantic' not in sys.modules\n"
        "print('PURE_STDLIB_OK')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-u", "-c", snippet],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "PURE_STDLIB_OK"
