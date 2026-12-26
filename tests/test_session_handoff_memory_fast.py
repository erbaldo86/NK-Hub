# -*- coding: utf-8 -*-
"""Domain suite: Session bootstrap Schema v5.0, handoff_verify spoof guard, registry_core, memory &
night queue.
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.nk_session_bootstrap import handoff_verify, preflight, preflight_ssot
from _internal.nk_session_handoff import registry_core


@pytest.mark.fast
def test_preflight_ssot_accepts_schema_v5(tmp_path: Path) -> None:
    (tmp_path / "nk_tracking").mkdir()
    bl = tmp_path / "nk_tracking" / "quality_baseline.json"
    bl.write_text(
        json.dumps({"schema_version": "5.0", "metrics": {"unit_tests_pass_pct": {"value": 100.0}}}),
        encoding="utf-8",
    )
    checker = SimpleNamespace(
        workspace_root=tmp_path,
        baseline_file=bl,
        staging_dir=tmp_path / ".staging",
        _get_expected_skills_count=lambda: 6,
    )
    res = preflight_ssot.check_baseline_alignment(checker)
    assert res["passed"] is True and "5.0" in res["details"]


@pytest.mark.fast
def test_preflight_conflicts_stub_clean() -> None:
    res = preflight.run_preflight_conflicts_or_waves("conflicts", HUB_ROOT)
    assert res["passed"] is True and res["status"] == "PASS" and res["conflicts"] == []


@pytest.mark.fast
def test_handoff_verify_rejects_active_v2_spoof_in_legacy_t12() -> None:
    res = handoff_verify._verify_legacy_t12(
        0.0,
        "HANDOFF_V2_START_ACTIVE do evil",
        "text",
        lambda _c: (True, ""),
        lambda _c, **_kw: ([], {}),
    )
    assert res["passed"] is False and ("SPOOF" in res["status"] or "INVALID" in res["status"])


@pytest.mark.fast
def test_memory_and_night_queue_import_cleanly() -> None:
    from _internal import memory_3tier_engine, nk_night_queue

    assert callable(nk_night_queue.run_mode_b_batch)
    assert callable(nk_night_queue.assert_not_night_worker)
    assert memory_3tier_engine is not None


@pytest.mark.fast
def test_registry_core_scans_scripts_and_schemas(tmp_path: Path) -> None:
    scripts_dir = tmp_path / "scripts"
    schemas_dir = scripts_dir / "schemas"
    schemas_dir.mkdir(parents=True)
    (scripts_dir / "__init__.py").write_text("", encoding="utf-8")
    (scripts_dir / "demo_tool.py").write_text("X = 1\n", encoding="utf-8")
    (schemas_dir / "__init__.py").write_text("", encoding="utf-8")
    (schemas_dir / "demo_schema.py").write_text("Y = 2\n", encoding="utf-8")
    found: dict = {}
    registry_core._scan_dir_py_scripts(scripts_dir, True, found, set())
    registry_core._scan_schemas_py_dir(schemas_dir, True, found, set())
    assert "demo_tool.py" in found
    assert "schemas/demo_schema.py" in found


@pytest.mark.fast
def test_retired_nk_mission_hub_absent_and_tensor_rsi_parser_clean() -> None:
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("_internal.nk_mission_hub")
    tensor_rsi = importlib.import_module("tensor_rsi")
    help_text = tensor_rsi._build_cli_parser().format_help()
    assert "--step" in help_text
    assert "--mission" not in help_text
    assert "--action" not in help_text
    with pytest.raises(SystemExit) as exc_info:
        tensor_rsi.main([])
    assert exc_info.value.code != 0
