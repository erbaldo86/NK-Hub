# -*- coding: utf-8 -*-
"""Test L1 veloci (Zero-Mock) per isolamento Cabina v3.0 Spin-Off, L0 bypass, temp_gc esteso e TTL sessioni."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from _internal.nk_hook_gate import pre_invocation_l0 as pil0, write_gate as wg
from _internal.nk_hook_gate.path_safety import (
    _classify_redirection_target_violation,
    _is_cabina_data_subpath,
    _is_cabina_workspace_root,
    _is_hub_sibling_cabina_target,
)
from _internal.nk_session_bootstrap import temp_gc as tgc
from _internal.nk_session_handoff.session_state import prune_session_tracking_dirs

pytestmark = [pytest.mark.fast, pytest.mark.grid_g2]


def _make_cabina_ws(tmp_path: Path) -> Path:
    cab = tmp_path / "NK_Cabina"
    for sub in ("state", "lab", "triage"):
        (cab / sub).mkdir(parents=True, exist_ok=True)
    (cab / ".cabina_control_plane").write_text("nk-cabina-control-plane-v3\n", encoding="utf-8")
    return cab


@pytest.mark.fast
def test_cabina_workspace_allows_data_files_and_blocks_code_and_staging(tmp_path: Path) -> None:
    """In workspace Cabina v3.0 state/lab/triage dati sono ammessi; codice, lock e .staging sono negati."""
    cab = _make_cabina_ws(tmp_path)
    assert _is_cabina_workspace_root(cab) is True
    assert _is_cabina_data_subpath(cab / "state" / "bus.jsonl", cab) is True
    assert _is_cabina_data_subpath(cab / "cabina.py", cab) is False

    res_state = wg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"Path": str(cab / "state" / "bus.jsonl")}}, project_root=cab)
    res_lab = wg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"Path": str(cab / "lab" / "ROADMAP_INDEX.md")}}, project_root=cab)
    res_triage = wg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"Path": str(cab / "triage" / "TRIAGE_INDEX.md")}}, project_root=cab)
    assert (res_state["decision"], res_lab["decision"], res_triage["decision"]) == ("allow", "allow", "allow")

    for forbidden in (
        cab / "cabina.py",
        cab / "cabina.json",
        cab / "state" / "evil.py",
        tmp_path / "NK_Hub" / "scripts" / "x.py",
        tmp_path / "NK Proget" / "Locale" / "App" / ".staging" / "lanes" / "l1" / "x.py",
    ):
        res = wg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"Path": str(forbidden)}}, project_root=cab)
        assert res["reason_code"] == "CABINA_CONTROL_PLANE_RO"


@pytest.mark.fast
def test_cabina_boundary_subpaths_and_redirection_guards(tmp_path: Path) -> None:
    """Verifica helper di confine Cabina e redirezione shell dentro/fuori root."""
    cab = _make_cabina_ws(tmp_path)
    assert _is_cabina_workspace_root(tmp_path) is False
    assert _is_cabina_data_subpath(tmp_path / "other" / "state" / "a.md", cab) is False
    assert _is_cabina_data_subpath(cab / "state", cab) is False
    assert _is_cabina_data_subpath(cab / "state" / "oracle_lock.json", cab) is False
    redir_den = _classify_redirection_target_violation(str(cab / "cabina.py"), cab)
    assert redir_den is not None and redir_den["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert _classify_redirection_target_violation(str(cab / "state" / "bus.jsonl"), cab) is None


@pytest.mark.fast
def test_hub_window_can_maintain_nk_cabina_except_lock_files(tmp_path: Path) -> None:
    """Dalla finestra NK Hub (strict_external=True) NK_Cabina/* e scrivibile ma mai lock o altri sibling."""
    hub = tmp_path / "NK_Hub"
    cab = tmp_path / "NK_Cabina"
    hub.mkdir(parents=True, exist_ok=True)
    cab.mkdir(parents=True, exist_ok=True)
    assert _is_hub_sibling_cabina_target(cab / "cabina.py", hub) is True
    assert _is_hub_sibling_cabina_target(cab, hub) is True
    assert _is_hub_sibling_cabina_target(cab / "oracle_lock.json", hub) is False
    assert _is_hub_sibling_cabina_target(tmp_path / "Other" / "x.py", hub) is False
    assert wg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"Path": str(cab / "cabina.py")}}, project_root=hub, strict_external=True)["decision"] == "allow"
    assert wg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"Path": str(cab / "oracle_lock.json")}}, project_root=hub, strict_external=True)["decision"] == "deny"
    oow_cab = "C:/outside_ws_other_cabina_test/x.py" if os.name == "nt" else "/outside_ws_other_cabina_test/x.py"
    assert wg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"Path": oow_cab}}, project_root=hub, strict_external=True)["decision"] == "deny"
    assert _is_hub_sibling_cabina_target(cab / "cabina.py", _make_cabina_ws(tmp_path / "w2")) is False


@pytest.mark.fast
def test_cabina_workspace_skips_l0_enforcement_noise(tmp_path: Path) -> None:
    """PreInvocation L0 restituisce None nel workspace Cabina senza iniettare [RULE-00.6-ENFORCE]."""
    cab = _make_cabina_ws(tmp_path)
    hooks_dir = tmp_path / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    tp = tmp_path / "transcript.jsonl"
    tp.write_text('{"type":"USER_INPUT","content":"aggiorna roadmap"}\n', encoding="utf-8")
    state: dict[str, object] = {}
    verdict = pil0._check_l0_gate_one_shot(str(tp), "cabina_cid_01", str(hooks_dir), state, 0, root=str(cab), last_prompt="aggiorna roadmap e pianifica")
    assert verdict is None
    assert "enforced_prompt_sha256" not in state


@pytest.mark.fast
def test_temp_gc_covers_extended_orphan_prefixes_in_dry_run(tmp_path: Path) -> None:
    """temp_gc include nk_v2_stills, nk_meas_, nk_post2pc_, nk_pres_unpack e li rileva in dry_run."""
    assert {"nk_v2_stills", "nk_meas_", "nk_post2pc_", "nk_pres_unpack"}.issubset(set(tgc._ORPHAN_TEMP_DIR_PREFIXES))
    fake_tmp, repo = tmp_path / "tmp_root", tmp_path / "repo"
    (repo / ".staging" / "lanes").mkdir(parents=True, exist_ok=True)
    stills = fake_tmp / "nk_v2_stills"
    stills.mkdir(parents=True, exist_ok=True)
    (stills / "frame.png").write_bytes(b"png")
    old_ts = time.time() - 7200.0
    os.utime(stills, (old_ts, old_ts))
    res = tgc.gc_stale_temp_artifacts(repo, max_age_hours=1.0, temp_root=fake_tmp, dry_run=True)
    assert "nk_v2_stills" in res["orphan_temp_removed"]
    assert stills.is_dir()


@pytest.mark.fast
def test_prune_session_tracking_dirs_enforces_max_age_days_even_under_limit(tmp_path: Path) -> None:
    """prune_session_tracking_dirs con max_age_days=14 rimuove sessioni >14g anche con <=5 dir totali."""
    sess_root = tmp_path / "nk_tracking" / "sessions"
    old_dir, fresh_dir, active_dir = sess_root / "sess_test_old_9991", sess_root / "sess_test_fresh_9992", sess_root / "sess_test_active_9993"
    old_dir.mkdir(parents=True, exist_ok=True)
    fresh_dir.mkdir(parents=True, exist_ok=True)
    active_dir.mkdir(parents=True, exist_ok=True)
    old_f = old_dir / "active_context.md"
    old_f.write_text("old\n", encoding="utf-8")
    (fresh_dir / "active_context.md").write_text("fresh\n", encoding="utf-8")
    (active_dir / "active_context.md").write_text("active\n", encoding="utf-8")
    old_ts = time.time() - 20.0 * 86400.0
    os.utime(old_f, (old_ts, old_ts))
    os.utime(old_dir, (old_ts, old_ts))
    os.utime(active_dir, (old_ts, old_ts))

    assert prune_session_tracking_dirs(tmp_path, max_sessions=5) == []
    assert prune_session_tracking_dirs(tmp_path, max_sessions=5, max_age_days=0) == []
    removed = prune_session_tracking_dirs(tmp_path, active_conversation_id="sess_test_active_9993", max_sessions=5, max_age_days=14)
    assert removed == ["sess_test_old_9991"]
    assert not old_dir.exists()
    assert fresh_dir.is_dir()
    assert active_dir.is_dir()


def _mk_sess_dir(sess_root: Path, name: str, age_s: float) -> Path:
    d = sess_root / name
    d.mkdir(parents=True, exist_ok=True)
    f = d / "active_context.md"
    f.write_text(f"{name}\n", encoding="utf-8")
    ts = time.time() - age_s
    os.utime(f, (ts, ts))
    os.utime(d, (ts, ts))
    return d


@pytest.mark.fast
def test_write_gate_ex06_reason_code_and_session_min_limit(tmp_path: Path) -> None:
    """Verifica reason_code EX-06 + strict_external su _check_direct_write_preconditions e max_sessions=1."""
    la_root = Path(os.environ.get("LOCALAPPDATA", str(tmp_path / "AppData" / "Local")))
    res_ex06 = wg._check_direct_write_preconditions(la_root / "nk_hub" / "commit_train.json", tmp_path, "", False)
    assert res_ex06 is not None
    assert res_ex06["reason_code"] == "PROTECTED_LOCALAPPDATA_NK_STATE"
    oow_path = Path("C:/outside_ws_cabina_test/evil.txt") if os.name == "nt" else Path("/outside_ws_cabina_test/evil.txt")
    res_oow = wg._check_direct_write_preconditions(oow_path, tmp_path, "", True)
    assert res_oow is not None
    assert res_oow["reason_code"] == "EXTERNAL_WRITE_DENIED"
    sess_root = tmp_path / "nk_tracking" / "sessions"
    _mk_sess_dir(sess_root, "sess_min_old_01", 200.0)
    fresh = _mk_sess_dir(sess_root, "sess_min_new_02", 5.0)
    assert prune_session_tracking_dirs(tmp_path, max_sessions=1) == ["sess_min_old_01"]
    assert fresh.is_dir()
