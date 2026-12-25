# -*- coding: utf-8 -*-
"""Domain suite: --audit-golfing CLI/helper checks and QD-TEST-MOCK-NO-SPEC HTTP .patch matrix."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path
from typing import Any

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(_ROOT / "scripts"))

import ast_guard_validator  # noqa: E402
from _internal.ast_guard_validator.anti_goodhart_rules import (  # noqa: E402
    collect_mock_import_aliases,
    match_spec_mock_name,
    match_spec_mock_name_aliased,
)
from _internal.ast_guard_validator.quality_diff_rules import (  # noqa: E402
    QualityDiffViolation,
    check_test_file_anti_megatest,
)

_REQUIRED_AUDIT_KEYS = {
    "passed",
    "files_scanned",
    "total_violations",
    "sast_critical",
    "violations",
    "quality_diff_violations",
    "quality_diff_details",
}

_GOLFED_SAMPLE = (
    "def f_semi(x: int) -> int:\n"
    "    a = x + 1; b = a + 2\n"
    "    return b\n"
    "\n"
    "def f_tab(x: int) -> int:\n"
    "\treturn x + 1\n"
    "\n"
    "def f_non4(x: int) -> int:\n"
    "  val = x + 1\n"
    "  return val\n"
    "\n"
    "def f_oneline(x: int) -> int:\n"
    "    if x: return 1\n"
    "    return 0\n"
)

_CLEAN_SAMPLE = (
    "def compute_total(x: int) -> int:\n    if x > 0:\n        return x + 1\n    return 0\n"
)


def _write_src_app(base: Path, code: str, name: str = "sample.py") -> Path:
    src_app = base / "src_app"
    src_app.mkdir(parents=True, exist_ok=True)
    (src_app / name).write_text(code, encoding="utf-8")
    return src_app


def _run_cli_json(
    capsys: pytest.CaptureFixture[str], argv: list[str]
) -> tuple[int, dict[str, Any]]:
    rc = ast_guard_validator.main(argv)
    raw = capsys.readouterr().out.strip()
    return rc, json.loads(raw)


def _mock_no_spec_viols(src: str, label: str) -> list[QualityDiffViolation]:
    tree = ast.parse(src, filename=label)
    viols = check_test_file_anti_megatest(tree, src, label, external_app=True)
    return [v for v in viols if v.rule_id == "QD-TEST-MOCK-NO-SPEC"]


def _golf_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [v for v in payload["quality_diff_details"] if v["rule_id"] == "QD-INDENT-GOLFING"]


def _golf_lines(rows: list[dict[str, Any]]) -> list[int]:
    return sorted(int(v["line_number"] or 0) for v in rows)


@pytest.mark.fast
def test_collect_golfing_audit_violations_lazy_export_and_behavior(tmp_path: Path) -> None:
    target = tmp_path / "src_app" / "golfed.py"
    items = [(target, _GOLFED_SAMPLE, _GOLFED_SAMPLE)]
    viols = ast_guard_validator.collect_golfing_audit_violations(items)
    lines = sorted(int(v.line_number or 0) for v in viols)
    assert all(v.rule_id == "QD-INDENT-GOLFING" for v in viols)
    assert lines == [2, 6, 9, 13]
    assert ast_guard_validator.collect_golfing_audit_violations([(target, "", _CLEAN_SAMPLE)]) == []


@pytest.mark.fast
def test_audit_golfing_cli_detects_unchanged_golfed_src_app(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src_app = _write_src_app(tmp_path, _GOLFED_SAMPLE, "golfed.py")

    rc_plain, plain = _run_cli_json(capsys, ["--target", str(src_app), "--json"])
    assert (rc_plain, plain["passed"], plain["total_violations"]) == (0, True, 0)

    rc_audit, audit = _run_cli_json(capsys, ["--target", str(src_app), "--audit-golfing", "--json"])
    assert (rc_audit, audit["passed"]) == (1, False)
    assert _REQUIRED_AUDIT_KEYS.issubset(audit)
    assert audit["total_violations"] >= 4
    assert audit["quality_diff_violations"] >= 4
    assert {v["rule"] for v in audit["violations"]} == {"QD-INDENT-GOLFING"}
    assert {v["rule_id"] for v in audit["quality_diff_details"]} == {"QD-INDENT-GOLFING"}


@pytest.mark.fast
def test_audit_golfing_allow_expansion_output_json_and_clean(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    golf_app = _write_src_app(tmp_path / "dirty", _GOLFED_SAMPLE, "golfed.py")
    out_file = tmp_path / "reports" / "golf_report.json"

    rc_exp, exp = _run_cli_json(
        capsys,
        [
            "--target",
            str(golf_app),
            "--audit-golfing",
            "--allow-expansion",
            "--output-json",
            str(out_file),
            "--json",
        ],
    )
    assert (rc_exp, exp["passed"]) == (1, False)
    assert json.loads(out_file.read_text(encoding="utf-8")) == exp
    assert all(v["severity"] == "MEDIUM" for v in exp["quality_diff_details"])

    clean_app = _write_src_app(tmp_path / "clean", _CLEAN_SAMPLE, "clean.py")
    rc_ok, clean = _run_cli_json(capsys, ["--target", str(clean_app), "--audit-golfing", "--json"])
    assert (rc_ok, clean["passed"]) == (0, True)
    assert (clean["quality_diff_violations"], clean["quality_diff_details"]) == (0, [])


@pytest.mark.fast
def test_audit_golfing_target_all_and_quality_diff_dedupe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = tmp_path / "ext_app"
    _write_src_app(repo, _GOLFED_SAMPLE, "golfed.py")
    monkeypatch.chdir(repo)

    rc_all, pay_all = _run_cli_json(capsys, ["--target", "all", "--audit-golfing", "--json"])
    assert (rc_all, pay_all["passed"], pay_all["quality_diff_violations"]) == (1, False, 4)

    staged = repo / ".staging" / "src_app" / "new_golfed.py"
    staged.parent.mkdir(parents=True)
    staged.write_text(_GOLFED_SAMPLE, encoding="utf-8")

    rc_qd, pay_qd = _run_cli_json(capsys, ["--target", str(staged), "--quality-diff", "--json"])
    qd_golf = _golf_rows(pay_qd)
    assert (rc_qd, len(qd_golf), _golf_lines(qd_golf)) == (1, 4, [2, 6, 9, 13])

    rc_both, pay_both = _run_cli_json(
        capsys, ["--target", str(staged), "--quality-diff", "--audit-golfing", "--json"]
    )
    golf_rows = _golf_rows(pay_both)
    dedupe_keys = [(v["file_path"], v["rule_id"], v["line_number"]) for v in golf_rows]
    assert (rc_both, len(dedupe_keys), len(set(dedupe_keys))) == (1, 4, 4)
    assert _golf_lines(golf_rows) == [2, 6, 9, 13]


@pytest.mark.fast
def test_audit_golfing_overlay_staging_both_directions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    golfed_compute = "def compute_total(x: int) -> int:\n    if x > 0: return x + 1\n    return 0\n"
    repo = tmp_path / "overlay_app"
    _write_src_app(repo, _CLEAN_SAMPLE, "service.py")
    stg_file = repo / ".staging" / "src_app" / "service.py"
    stg_file.parent.mkdir(parents=True)
    stg_file.write_text(golfed_compute, encoding="utf-8")
    monkeypatch.chdir(repo)

    rc_fail, pay_fail = _run_cli_json(
        capsys, ["--target", "all", "--overlay-staging", "--audit-golfing", "--json"]
    )
    assert (rc_fail, pay_fail["passed"]) == (1, False)
    assert {v["rule"] for v in pay_fail["violations"]} == {"QD-INDENT-GOLFING"}
    assert _golf_lines(_golf_rows(pay_fail)) == [2]

    _write_src_app(repo, golfed_compute, "service.py")
    stg_file.write_text(_CLEAN_SAMPLE, encoding="utf-8")
    rc_pass, pay_pass = _run_cli_json(
        capsys, ["--target", "all", "--overlay-staging", "--audit-golfing", "--json"]
    )
    assert (rc_pass, pay_pass["passed"], pay_pass["total_violations"]) == (0, True, 0)
    assert pay_pass.get("quality_diff_violations", 0) == 0


@pytest.mark.fast
def test_audit_golfing_text_mode_exit_code_parity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clean_app = _write_src_app(tmp_path / "clean_txt", _CLEAN_SAMPLE, "ok.py")
    rc_clean = ast_guard_validator.main(["--target", str(clean_app), "--audit-golfing"])
    out_clean = capsys.readouterr().out
    assert rc_clean == 0
    assert "PASSED" in out_clean
    assert "QD-INDENT-GOLFING" not in out_clean

    dirty_app = _write_src_app(tmp_path / "dirty_txt", _GOLFED_SAMPLE, "bad.py")
    rc_dirty = ast_guard_validator.main(["--target", str(dirty_app), "--audit-golfing"])
    out_dirty = capsys.readouterr().out
    assert rc_dirty == 1
    assert "QD-INDENT-GOLFING" in out_dirty
    assert "FAILED" in out_dirty


@pytest.mark.fast
def test_audit_golfing_else_finally_suites_and_elif_clean(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad_src = (
        "def f_branch(x: int) -> int:\n"
        "    if x > 1:\n"
        "        return 2\n"
        "    elif x == 1:\n"
        "        return 1\n"
        "    else : return 0\n"
        "\n"
        "def f_final(cleanup) -> int:\n"
        "    try:\n"
        "        return 1\n"
        "    finally: cleanup()\n"
        "\n"
        "def f_loop(items: list[int]) -> int:\n"
        "    for item in items:\n"
        "        if item < 0:\n"
        "            break\n"
        "    else: return 0\n"
        "    return 1\n"
    )
    clean_src = (
        "def f_clean(x: int, cleanup) -> int:\n"
        "    try:\n"
        "        if x > 1:\n"
        "            return 2\n"
        "        elif x == 1:\n"
        "            return 1\n"
        "        else:\n"
        "            return 0\n"
        "    finally:\n"
        "        cleanup()\n"
    )
    bad_app = _write_src_app(tmp_path / "alt_bad", bad_src, "alt_bad.py")
    rc_bad, pay_bad = _run_cli_json(capsys, ["--target", str(bad_app), "--audit-golfing", "--json"])
    rows = _golf_rows(pay_bad)
    by_line = {v["line_number"]: v["message"] for v in rows}
    assert (rc_bad, pay_bad["passed"], _golf_lines(rows)) == (1, False, [6, 11, 17])
    assert "(else)" in by_line[6]
    assert "(finally)" in by_line[11]
    assert "(else)" in by_line[17]

    ok_app = _write_src_app(tmp_path / "alt_ok", clean_src, "alt_ok.py")
    rc_ok, pay_ok = _run_cli_json(capsys, ["--target", str(ok_app), "--audit-golfing", "--json"])
    assert (rc_ok, pay_ok["passed"], pay_ok["quality_diff_violations"]) == (0, True, 0)


@pytest.mark.fast
def test_http_patch_matrix_produces_zero_mock_no_spec() -> None:
    exprs = (
        "cli.patch",
        "client.patch",
        "app_client.patch",
        "async_client.patch",
        "httpx.patch",
        "requests.patch",
        "session.patch",
        "TestClient(app).patch",
        "self.client.patch",
    )
    matches = [match_spec_mock_name(ast.parse(e, mode="eval").body) for e in exprs]
    assert matches == [None] * len(exprs)

    src = (
        "def test_http_matrix(cli, client, app_client, async_client, httpx, requests, session):\n"
        "    r1 = cli.patch('/a', json={})\n"
        "    r2 = client.patch('/b')\n"
        "    r3 = app_client.patch('/c')\n"
        "    r4 = async_client.patch('/d')\n"
        "    r5 = httpx.patch('https://example.test/e')\n"
        "    r6 = requests.patch('https://example.test/f')\n"
        "    r7 = session.patch('/g')\n"
        "    r8 = TestClient(app).patch('/h')\n"
        "    assert (r1, r2, r3, r4, r5, r6, r7, r8) is not None\n"
        "\n"
        "class TestHttpSelfClient:\n"
        "    def test_self_client_patch(self):\n"
        "        res = self.client.patch('/i', json={'ok': True})\n"
        "        assert res.status_code == 200\n"
    )
    assert _mock_no_spec_viols(src, "tests/test_http_matrix_fast.py") == []


@pytest.mark.fast
def test_unspecced_mock_matrix_caught_and_specced_passes() -> None:
    unspecced_src = (
        "@patch('pkg.mod.decorated')\n"
        "def test_unspecced(dec_mock, mocker):\n"
        "    p1 = patch('pkg.mod.bare')\n"
        "    p2 = mock.patch('pkg.mod.m')\n"
        "    p3 = unittest.mock.patch('pkg.mod.um')\n"
        "    p4 = mocker.patch('pkg.mod.mk')\n"
        "    p5 = patch.object(object, 'attr')\n"
        "    m1 = MagicMock()\n"
        "    m2 = Mock()\n"
        "    m3 = AsyncMock()\n"
        "    assert (dec_mock, p1, p2, p3, p4, p5, m1, m2, m3) is not None\n"
    )
    caught = _mock_no_spec_viols(unspecced_src, "tests/test_unspecced_fast.py")
    assert sorted(int(v.line_number or 0) for v in caught) == [1, 3, 4, 5, 6, 7, 8, 9, 10]

    specced_src = (
        "@patch('pkg.mod.decorated', autospec=True)\n"
        "def test_specced(dec_mock, mocker):\n"
        "    p1 = patch('pkg.mod.bare', autospec=True)\n"
        "    p2 = mock.patch('pkg.mod.m', spec=object)\n"
        "    p3 = unittest.mock.patch('pkg.mod.um', spec_set=object)\n"
        "    p4 = mocker.patch('pkg.mod.mk', autospec=True)\n"
        "    p5 = patch.object(object, 'attr', autospec=True)\n"
        "    m1 = MagicMock(spec=object)\n"
        "    m2 = Mock(spec_set=object)\n"
        "    m3 = AsyncMock(autospec=True)\n"
        "    assert (dec_mock, p1, p2, p3, p4, p5, m1, m2, m3) is not None\n"
    )
    assert _mock_no_spec_viols(specced_src, "tests/test_specced_fast.py") == []


@pytest.mark.fast
def test_cloud_platform_admin_billing_http_patch_readonly() -> None:
    target = Path(
        r"C:\Antigravity\NK Proget\Locale\NK-Cloud-Platform"
        r"\tests\test_admin_billing_and_ui.py"
    )
    if target.is_file():
        src = target.read_text(encoding="utf-8-sig")
        label = target.as_posix()
        assert "client.patch(" in src
    else:
        src = (
            "def test_billing_fallback(client):\n"
            "    resp = client.patch('/platform/admin/tenants/T1/billing', json={})\n"
            "    assert resp.status_code == 200\n"
        )
        label = "tests/test_admin_billing_and_ui.py"
        assert "client.patch(" in src

    assert _mock_no_spec_viols(src, label) == []

    injected_src = (
        src
        + "\n\ndef test_injected_unspecced_patch():\n"
        + "    patched = patch('a.b')\n"
        + "    assert patched is not None\n"
    )
    injected = _mock_no_spec_viols(injected_src, label)
    assert len(injected) == 1
    assert injected[0].symbol_name == "test_injected_unspecced_patch"


@pytest.mark.fast
def test_aliased_mock_imports_caught_and_http_patch_clean() -> None:
    src = (
        "from unittest import mock as m\n"
        "import unittest.mock as um\n"
        "import mock as mk\n"
        "from unittest.mock import patch as mp\n"
        "from unittest.mock import MagicMock as MM, Mock as M, AsyncMock as AM\n"
        "\n"
        "def test_aliased_unspecced():\n"
        "    a = m.patch('pkg.mod.a')\n"
        "    b = um.patch('pkg.mod.b')\n"
        "    c = um.patch.object(object, 'c')\n"
        "    d = mp('pkg.mod.d')\n"
        "    e = mp.object(object, 'e')\n"
        "    f = MM()\n"
        "    g = M()\n"
        "    h = AM()\n"
        "    i = mk.patch('pkg.mod.i')\n"
        "    j = um.MagicMock()\n"
        "    assert (a, b, c, d, e, f, g, h, i, j) is not None\n"
        "\n"
        "def test_aliased_specced_and_http(cli, client, httpx):\n"
        "    s1 = m.patch('pkg.mod.a', autospec=True)\n"
        "    s2 = um.patch('pkg.mod.b', spec=object)\n"
        "    s3 = um.patch.object(object, 'c', autospec=True)\n"
        "    s4 = mp('pkg.mod.d', autospec=True)\n"
        "    s5 = MM(spec=object)\n"
        "    r1 = cli.patch('/items/1', json={'ok': True})\n"
        "    r2 = client.patch('/items/2')\n"
        "    r3 = httpx.patch('https://example.test/3')\n"
        "    assert (s1, s2, s3, s4, s5, r1, r2, r3) is not None\n"
    )
    tree = ast.parse(src, filename="tests/test_aliased_mocks_fast.py")
    mod_al, patch_al, cls_al = collect_mock_import_aliases(tree)
    assert (mod_al, patch_al, cls_al) == (
        frozenset({"m", "um", "mk"}),
        frozenset({"mp"}),
        frozenset({"MM", "M", "AM"}),
    )
    cli_expr = ast.parse("cli.patch", mode="eval").body
    um_obj_expr = ast.parse("um.patch.object", mode="eval").body
    assert match_spec_mock_name_aliased(cli_expr, mod_al, patch_al, cls_al) is None
    assert match_spec_mock_name_aliased(um_obj_expr, mod_al, patch_al, cls_al) == "patch.object"

    caught = _mock_no_spec_viols(src, "tests/test_aliased_mocks_fast.py")
    assert {v.symbol_name for v in caught} == {"test_aliased_unspecced"}
    assert sorted(int(v.line_number or 0) for v in caught) == [8, 9, 10, 11, 12, 13, 14, 15, 16, 17]


@pytest.mark.fast
def test_falsy_spec_literals_caught_as_mock_no_spec() -> None:
    src = (
        "from unittest import mock as m\n"
        "from unittest.mock import MagicMock as MM\n"
        "\n"
        "def test_falsy_specs():\n"
        "    p1 = patch('a.b', autospec=False)\n"
        "    m1 = MagicMock(spec=None)\n"
        "    m2 = Mock(spec_set=False)\n"
        "    m3 = AsyncMock(spec_set=None)\n"
        "    p2 = m.patch('a.b', autospec=False)\n"
        "    m4 = MM(spec=None)\n"
        "    assert (p1, m1, m2, m3, p2, m4) is not None\n"
        "\n"
        "def test_valid_spec_passes():\n"
        "    p1 = patch('a.b', autospec=False, spec=object)\n"
        "    m1 = MagicMock(spec=object)\n"
        "    m2 = MM(spec_set=object)\n"
        "    assert (p1, m1, m2) is not None\n"
    )
    caught = _mock_no_spec_viols(src, "tests/test_falsy_specs_fast.py")
    assert all(v.symbol_name == "test_falsy_specs" for v in caught)
    assert sorted(int(v.line_number or 0) for v in caught) == [5, 6, 7, 8, 9, 10]
