# -*- coding: utf-8 -*-
"""Test L1 veloci (Zero-Mock) per isolamento Cabina v3.0 Spin-Off, L0 bypass, temp_gc esteso e TTL sessioni."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from _internal.nk_hook_gate import cabina_l0_nudge as cln, pre_invocation as pi, pre_invocation_l0 as pil0, write_gate as wg
from _internal.nk_hook_gate.path_safety import (
    _classify_redirection_target_violation,
    _is_cabina_data_subpath,
    _is_cabina_workspace_root,
    _is_hub_sibling_cabina_target,
    _is_root_diagnostics_path,
    _is_safe_redirection_target,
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


def _make_junction_or_symlink(link_p: Path, target_p: Path) -> None:
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target_p), str(link_p))
    else:
        os.symlink(target_p, link_p, target_is_directory=True)


def _remove_junction_or_symlink(link_p: Path) -> None:
    if os.name == "nt":
        os.rmdir(str(link_p))
    else:
        os.unlink(str(link_p))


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
    hub = tmp_path / "hub_diag"
    assert _is_root_diagnostics_path(hub / "nk_diagnostics" / "out.json", (hub,)) is True
    assert _is_root_diagnostics_path(hub / "scripts" / "x.py", (hub,)) is False
    assert _is_root_diagnostics_path(hub, (hub,)) is False
    assert _is_root_diagnostics_path(tmp_path / "other" / "nk_diagnostics" / "x.json", (hub,)) is False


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


@pytest.mark.fast
def test_cabina_extended_js_ts_exec_exts_blocked(tmp_path: Path) -> None:
    """Blocca le 5 estensioni JS/TS eseguibili nel workspace Cabina."""
    cab = _make_cabina_ws(tmp_path)
    for ext in (".js", ".mjs", ".cjs", ".ts", ".mts"):
        bad = cab / "state" / f"drop{ext}"
        assert _is_cabina_data_subpath(bad, cab) is False
        res = wg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"Path": str(bad)}}, project_root=cab)
        assert res["reason_code"] == "CABINA_CONTROL_PLANE_RO"


@pytest.mark.fast
def test_cabina_extended_jsx_ps_exec_exts_and_temp_redir_blocked(tmp_path: Path) -> None:
    """Blocca le 5 estensioni JSX/PS1/WSF e le redirezioni shell %TEMP% dal workspace Cabina."""
    cab = _make_cabina_ws(tmp_path)
    for ext in (".cts", ".jsx", ".tsx", ".psm1", ".wsf"):
        bad = cab / "state" / f"drop{ext}"
        assert _is_cabina_data_subpath(bad, cab) is False
        res = wg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"Path": str(bad)}}, project_root=cab)
        assert res["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert [_is_safe_redirection_target(t, cab) for t in ("nul", "/dev/null", "$null")] == [True, True, True]
    assert _is_safe_redirection_target("%TEMP%\\evil.py", cab) is False
    assert _is_safe_redirection_target(str(cab / "state" / "bus.jsonl"), cab) is False
    res_tmp = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "echo x > %TEMP%\\evil.py"}}, project_root=cab)
    assert res_tmp["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "echo x > nul"}}, project_root=cab)["decision"] == "allow"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "echo x > state/bus.jsonl"}}, project_root=cab)["decision"] == "allow"


@pytest.mark.fast
def test_cabina_l0_nudge_opt_in_and_epoch_latch(tmp_path: Path) -> None:
    """Verifica opt-in l0_nudge, latch 1-shot/epoch e integrazione con _check_l0_gate_one_shot."""
    cab = _make_cabina_ws(tmp_path)
    assert cln.build_cabina_l0_nudge("", "hi", {}, 0) is None
    assert cln.build_cabina_l0_nudge(cab, "", {}, 0) is None
    assert cln.build_cabina_l0_nudge(cab, "stato", {}, 0) is None
    marker = cab / ".cabina_control_plane"
    marker.write_text(json.dumps({"l0_nudge": False}), encoding="utf-8")
    assert cln.build_cabina_l0_nudge(cab, "stato", {}, 0) is None
    marker.write_text(json.dumps({"l0_nudge": True}), encoding="utf-8")
    state: dict[str, object] = {}
    msg = cln.build_cabina_l0_nudge(cab, "stato", state, 0)
    assert isinstance(msg, str) and msg.startswith("[CABINA-L0]") and len(msg) <= 180
    assert "RULE-00.6" not in msg and "AWAIT_CONFIRM" not in msg and state["cabina_l0_nudge_epoch"] == "0"
    assert cln.build_cabina_l0_nudge(cab, "stato", state, 0) is None
    assert cln.build_cabina_l0_nudge(cab, "stato", state, 1) == msg
    tp = tmp_path / "tp.jsonl"
    tp.write_text('{"type":"USER_INPUT","content":"stato"}\n', encoding="utf-8")
    assert pil0._check_l0_gate_one_shot(str(tp), "cid_l0_opt", str(tmp_path), {}, 0, root=str(cab), last_prompt="stato") == msg
    assert pil0._check_l0_gate_one_shot(str(tp), "cid_l0_opt", None, {}, 0, root=str(tmp_path), last_prompt="esegui task") is None


@pytest.mark.fast
def test_cabina_l0_nudge_cfg_kill_switch_and_reparse(tmp_path: Path) -> None:
    """Verifica kill-switch cabina.json#l0.enabled=false, JSON corrotto e reparse su cabina.json."""
    cab = _make_cabina_ws(tmp_path)
    (cab / ".cabina_control_plane").write_text(json.dumps({"l0_nudge": True}), encoding="utf-8")
    cfg_p = cab / "cabina.json"
    cfg_p.write_text(json.dumps({"l0": "non-dict"}), encoding="utf-8")
    assert cln.build_cabina_l0_nudge(cab, "stato", {}, 0) == cln._NUDGE_TEXT
    cfg_p.write_text(json.dumps({"l0": {"enabled": False}}), encoding="utf-8")
    assert cln.build_cabina_l0_nudge(cab, "stato", {}, 1) is None
    cfg_p.write_text("{corrupt", encoding="utf-8")
    assert cln.build_cabina_l0_nudge(cab, "stato", {}, 2) is None
    cfg_p.unlink()
    _make_junction_or_symlink(cfg_p, cab / "state")
    assert cln.build_cabina_l0_nudge(cab, "stato", {}, 3) is None


@pytest.mark.fast
def test_cabina_l0_nudge_malformed_oversize_junction_and_latency(tmp_path: Path) -> None:
    """Verifica fail-closed su JSON invalido, oversize, directory, junction e latenza < 500ms."""
    assert cln.is_cabina_root(None) is False
    cab = _make_cabina_ws(tmp_path)
    marker = cab / ".cabina_control_plane"
    assert cln._read_json_cached(tmp_path / "missing.json") is None
    assert cln._read_json_cached(cab / "state") is None
    marker.write_text(json.dumps([]), encoding="utf-8")
    assert cln.build_cabina_l0_nudge(cab, "stato", {}, 0) is None
    marker.write_text("{bad", encoding="utf-8")
    assert cln.build_cabina_l0_nudge(cab, "stato", {}, 0) is None
    marker.write_text('{"l0_nudge":true,"p":"' + ("a" * 65537) + '"}', encoding="utf-8")
    assert cln.build_cabina_l0_nudge(cab, "stato", {}, 0) is None and cln._read_bounded_bytes(marker) is None
    marker.write_text(json.dumps({"l0_nudge": True}), encoding="utf-8")
    junc = tmp_path / "cab_junc"
    _make_junction_or_symlink(junc, cab)
    assert cln.is_cabina_root(junc) is False and cln._lstat_regular(junc) is None
    assert cln.build_cabina_l0_nudge(junc, "stato", {}, 0) is None
    assert cln.build_cabina_l0_nudge(cab, "stato", {}, 0) is not None
    t0 = time.perf_counter()
    assert cln.build_cabina_l0_nudge(cab, "stato", {}, 1) is not None
    assert (time.perf_counter() - t0) * 1000.0 < 500.0


@pytest.mark.fast
def test_cabina_pre_invocation_reanchor_and_epoch_hydration(tmp_path: Path) -> None:
    """Verifica reanchor post-compattazione Cabina vs Hub e idratazione cabina_l0_nudge_epoch."""
    assert "cabina_l0_nudge_epoch" in pi._EXTRA_L0_STR_KEYS
    hydrated: dict[str, object] = {}
    pi._hydrate_extra_grants({"cabina_l0_nudge_epoch": "4"}, hydrated)
    assert hydrated["cabina_l0_nudge_epoch"] == "4"
    cab, hub = _make_cabina_ws(tmp_path), tmp_path / "hub"
    hub.mkdir()
    msgs_cab: list[str] = []
    pi._append_reanchor_and_resume(msgs_cab, [str(cab)], "cid_re", {"checkpoint_byte_offset": 10}, "", "", True, 0, 1)
    assert "CHARTER.md" in msgs_cab[0] and "GLOSSARY_L0.md" in msgs_cab[0] and "state/ECOSYSTEM_STATE.md" in msgs_cab[0]
    assert "active_context.md" not in msgs_cab[0]
    msgs_hub: list[str] = []
    pi._append_reanchor_and_resume(msgs_hub, [str(hub)], "cid_re", {"checkpoint_byte_offset": 10}, "", "", True, 0, 1)
    assert "nk_tracking/active_context.md" in msgs_hub[0]


@pytest.mark.fast
def test_cabina_pre_invocation_z3_user_md_and_post_eval(tmp_path: Path) -> None:
    """Verifica user_md Z3 Cabina vs Hub in PreInvocation e PostInvocation senza subprocess."""
    cab = _make_cabina_ws(tmp_path)
    assert "CHARTER.md" in pi._build_z3_user_md(50000, 30, is_cabina=True)
    assert "active_context.md" in pi._build_z3_user_md(50000, 30, is_cabina=False)
    z3_state = {"compaction_epoch": 1, "z2_last_spawn_epoch": 1, "z2_last_spawn_ts": time.time()}
    z3_pre = pi._apply_zone_eval_action([], [str(cab)], "", "cid_z3", {}, z3_state, {"cooldown_s": 60}, (True, True, True), 50000, 30, 1)
    assert isinstance(z3_pre, str) and "CHARTER.md" in z3_pre
    z3_post = pi._handle_postinvocation_eval([str(cab)], "", "cid_z3", {}, z3_state, {"cooldown_s": 60}, (True, True), 50000, 30, 1, False)
    assert "CHARTER.md" in str(z3_post.get("metadata", {}).get("user_markdown", ""))


@pytest.mark.fast
def test_cabina_shell_flags_aliases_git_tar_and_allow_data(tmp_path: Path) -> None:
    """Verifica blocchi flag/alias/git/tar e scrittura dati shell consentita in Cabina."""
    from _internal.nk_hook_gate import turbo_policy_guard as tpg

    cab = _make_cabina_ws(tmp_path)
    r_sc_ok = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": 'Set-Content state/bus.jsonl "hello"'}}, project_root=cab)
    r_sc_bad = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "Set-Content -Path:cabina.py -Value x"}}, project_root=cab)
    r_cli = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "cli cabina.py"}}, project_root=cab)
    r_git_ok = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "git status"}}, project_root=cab)
    r_git_br = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "git branch new_br"}}, project_root=cab)
    r_git_add = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "git add cabina.py"}}, project_root=cab)
    r_tar = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "tar -cf out.tar state/bus.jsonl"}}, project_root=cab)
    assert (r_sc_ok["decision"], r_git_ok["decision"]) == ("allow", "allow")
    assert r_sc_bad["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert r_cli["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert r_git_br["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert r_git_add["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert r_tar["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert tpg._extract_delete_target_from_tok("-pa:cabina.py", "ri") == "cabina.py"
    assert tpg._extract_delete_target_from_tok("-lp:state/a.md", "ri") == "state/a.md"
    assert tpg._extract_delete_target_from_tok("-path=C:\\foo\\bar.py", "ri") == "C:\\foo\\bar.py"
    assert tpg._extract_delete_target_from_tok("-lp=C:\\foo\\a.md", "ri") == "C:\\foo\\a.md"
    assert tpg._extract_delete_target_from_tok("-li:cabina.py", "ri") == "cabina.py"
    assert tpg._extract_delete_target_from_tok("-l=C:\\x\\a.py", "ri") == "C:\\x\\a.py"
    assert wg._extract_path_prefix_arg("--out=a.py") is None


@pytest.mark.fast
def test_cabina_git_env_and_ps_abbreviated_flags(tmp_path: Path) -> None:
    """Verifica blocchi su flag PS abbreviati, env -S/--split e flag git rischiosi in Cabina."""
    cab = _make_cabina_ws(tmp_path)
    blocked_cmds = (
        'Set-Content "state/bus.jsonl" -Path "cabina.py"',
        'Set-Content "state/bus.jsonl" -Literal:cabina.py',
        'Set-Content "state/bus.jsonl" -Literal "cabina.py"',
        'Set-Content -va "state/bus.jsonl" "cabina.py"',
        "env git add cabina.py",
        "env tar -cf out.tar state/bus.jsonl",
        'env -S "git add cabina.py"',
        'env --split="git add cabina.py"',
        'env --s="git add cabina.py"',
        "env -u FOO -- git add cabina.py",
        "env -iu FOO git add cabina.py",
        "env -iC /tmp tar -cf out.tar state/bus.jsonl",
        'env -ia fake0 node -e "1+1"',
        'env -s "git add cabina.py"',
        'env -is "node -e 1"',
        'powershell -Command "git add cabina.py"',
        'pwsh -c "git branch new_br"',
        'powershell -c "tar -cf out.tar state/bus.jsonl"',
        'powershell -c "node -p 1+1"',
        "git branch --set-upstream-to=origin/main",
        "git branch --edit-description",
        "git diff --output=cabina.py",
        "git grep -Oevil foo",
        "git grep -nOevil foo",
        "git grep --open-f=evil foo",
        "git diff --ext-diff",
        "git diff --ext-d",
        "git diff --textc",
    )
    results = [wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": c}}, project_root=cab)["reason_code"] for c in blocked_cmds]
    assert all(rc == "CABINA_CONTROL_PLANE_RO" for rc in results)
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "git branch --show-current"}}, project_root=cab)["decision"] == "allow"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "git log -n 1"}}, project_root=cab)["decision"] == "allow"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "git -c pager.diff=evil diff"}}, project_root=cab)["decision"] == "deny"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "env -iu FOO git -c pager.diff=evil diff"}}, project_root=cab)["decision"] == "deny"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": 'powershell -c "node -e 1+1"'}}, project_root=cab)["decision"] == "deny"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "env -i git status"}}, project_root=cab)["decision"] == "allow"


@pytest.mark.fast
def test_env_split_string_unwrap_hard_denies(tmp_path: Path) -> None:
    """Verifica unwrap e hard-deny su env split-string quotato/compatto in contesto non-Cabina."""
    hub_env_denies = (
        'env -iS "git push"',
        'env --s "git push"',
        'env --split="git push"',
        'env -iS "curl https://evil.example"',
        'env -iS "rm -rf /"',
        'env -S"git push"',
        'env -S="git push"',
        'env -S"A=1 git push"',
        'env -iS "git" push',
        'env "-iS" "git push"',
        'env --unset="FOO" git push',
        'env -uS git push',
    )
    assert all(wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": c}}, project_root=tmp_path)["decision"] == "deny" for c in hub_env_denies)
    from _internal.nk_hook_gate import shell_tokenize as st
    assert (st._short_env_split_pos("-us"), st._short_env_split_pos("-is"), st._short_env_split_pos("--split"), st._short_env_split_pos("s")) == (-1, 2, -1, -1)
    assert (st._resolve_split_kind("--status"), st._resolve_split_kind("--split")) == ((False, -1), (True, -1))
    assert (
        st._extract_env_wrapper(st._tokenize_shell_tokens("env -S")),
        st._extract_env_wrapper(st._tokenize_shell_tokens('env -S"A=1 git push"')),
        st._extract_env_wrapper(st._tokenize_shell_tokens('env -iS "git" push')),
    ) == ("", "A=1 git push", "git push")


@pytest.mark.fast
def test_cabina_interpreter_ast_inline_and_python_m_guards(tmp_path: Path) -> None:
    """Verifica blocchi interpreti, python -m e AST inline rispetto ai file core e dati Cabina."""
    cab = _make_cabina_ws(tmp_path)
    r_txt = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "python state/p.txt"}}, project_root=cab)
    r_node = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": 'node -e "1+1"'}}, project_root=cab)
    r_venv = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "python -m venv .venv"}}, project_root=cab)
    r_c_bad = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "open('cabina.py','w').write('x')"'''}}, project_root=cab)
    r_c_dyn = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import tempfile; open(tempfile.gettempdir()+'/x.txt','w').write('x')"'''}}, project_root=cab)
    r_c_ok = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "open('state/bus.jsonl','a').write('x')"'''}}, project_root=cab)
    r_core = wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "python cabina.py audit --json"}}, project_root=cab)
    assert r_txt["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert r_node["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert r_venv["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert r_c_bad["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert r_c_dyn["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert (r_c_ok["decision"], r_core["decision"]) == ("allow", "allow")
    import ast
    from _internal.nk_hook_gate import ast_inline_guard as aig
    r_sym = aig._classify_dynamic_ast_hints(ast.parse("p", mode="eval").body, symtab={"p": [ast.Constant("NK Proget/Online")]})
    assert r_sym is not None and r_sym.get("reason_code") == "NK_PROGET_ONLINE_READONLY"
    for cmd_b in ('env node -e "1+1"', "env python state/p.txt", "env python3.13 -m venv .venv"):
        assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": cmd_b}}, project_root=cab)["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    for cmd_c in (
        '''env -i python -c "import subprocess; subprocess.run(['git','add','.'])"''',
        '''env -u FOO -- python3.13 -c "import subprocess; subprocess.run(['node','-e','1+1'])"''',
        '''env -a fake0 python -c "import subprocess; subprocess.run(['git','add','.'])"''',
        '''env -iu FOO python3.13 -c "import subprocess; subprocess.run(['node','-e','1+1'])"''',
        '''env --unset FOO python -c "open('cabina.py','w').write('x')"''',
        '''FOO=1 python3.13.cmd -c "open('cabina.py','w').write('x')"''',
    ):
        assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": cmd_c}}, project_root=cab)["decision"] == "deny"
    assert aig.extract_python_inline_c_payloads([("tar", "tar", False), ("-cf", "-cf", False), ("a", "a", False)]) == ([], set())


@pytest.mark.fast
def test_cabina_mcp_pathless_dual_key_multiedit_and_fastpath_bailout(tmp_path: Path) -> None:
    """Verifica blocchi MCP pathless, dual-key smuggling, multi_edit e bail-out fast-path Cabina."""
    import nk_hook_gate as nhg
    from _internal.nk_hook_gate import cli_dispatch as cd

    cab = _make_cabina_ws(tmp_path)
    r_push = wg.evaluate_pre_tool_use({"tool_name": "call_mcp_tool", "tool_input": {"ServerName": "nk-gate_nk-sovereign-mcp", "ToolName": "nk_git_push", "Arguments": {}}}, project_root=cab)
    r_prom = wg.evaluate_pre_tool_use({"tool_name": "call_mcp_tool", "tool_input": {"ServerName": "nk-gate_nk-sovereign-mcp", "ToolName": "nk_promote_and_refreeze", "Arguments": {}}}, project_root=cab)
    r_stat = wg.evaluate_pre_tool_use({"tool_name": "call_mcp_tool", "tool_input": {"ServerName": "nk-gate_nk-sovereign-mcp", "ToolName": "nk_preflight_status", "Arguments": {}}}, project_root=cab)
    r_dual = wg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"Path": str(cab / "state" / "a.md"), "TargetFile": str(cab / "cabina.py")}}, project_root=cab)
    r_me = wg.evaluate_pre_tool_use({"tool_name": "multi_edit", "tool_input": {"edits": [{"Path": str(cab / "cabina.py")}]}}, project_root=cab)
    junc = tmp_path / "cab_junc_cd"
    _make_junction_or_symlink(junc, cab)
    ns = SimpleNamespace(shadow=False, target="", command="", content="", project_root=str(cab), native_contract=True)
    stg_pay = {"tool_name": "write_file", "tool_input": {"Path": str(cab / ".staging" / "lanes" / "l1" / "x.py")}}
    assert (r_push["reason_code"], r_prom["reason_code"]) == ("CABINA_CONTROL_PLANE_RO", "CABINA_CONTROL_PLANE_RO")
    assert r_stat["decision"] == "allow"
    assert r_dual["reason_code"] == "DUAL_KEY_TARGET_SMUGGLING"
    assert r_me["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert nhg._inline_has_cabina_ws({"workspacePaths": [str(cab)]}, str(tmp_path)) is True
    assert cd._resolve_proj_root_path(str(junc), {}) == Path(os.path.abspath(str(junc)))
    assert cd._resolve_proj_root_path(str(cab), {}) == Path(os.path.abspath(str(cab)))
    assert cd._fast_staging_write_gate_resp(ns, stg_pay, conv_id="cid_cab") is None
    assert cd._resolve_cabina_cand_dir(str(tmp_path)) is None
    assert nhg._inline_safe_ws_non_cabina(str(cab), {}) is None
    assert nhg._inline_has_cabina_ws({}, str(tmp_path)) is False
    assert nhg._inline_has_cabina_ws({"workspacePaths": [str(tmp_path)], "workspace_paths": [str(cab)]}, str(tmp_path)) is True


@pytest.mark.fast
def test_cabina_allowlist_hardlink_junction_asymmetry_and_non_hub_sibling(tmp_path: Path) -> None:
    """Verifica allowlist chiusa, hardlink NTFS, asimmetria junction e sibling non-Hub."""
    cab = _make_cabina_ws(tmp_path)
    (cab / "cabina.py").write_text("x = 1\n", encoding="utf-8")
    hl_p = cab / "state" / "link.txt"
    os.link(cab / "cabina.py", hl_p)
    junc = tmp_path / "cab_junc_asym"
    _make_junction_or_symlink(junc, cab)
    other = tmp_path / "OtherProj"
    other.mkdir()
    r_pth = wg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"Path": str(cab / "state" / "a.pth")}}, project_root=cab)
    r_hta = wg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"Path": str(cab / "state" / "a.hta")}}, project_root=cab)
    r_noext = wg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"Path": str(cab / "state" / "README")}}, project_root=cab)
    r_hl = wg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"Path": str(hl_p)}}, project_root=cab)
    r_pre = wg._check_direct_write_preconditions(cab / "cabina.py", cab, "", False)
    r_junc = wg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"Path": str(junc / "cabina.py")}}, project_root=junc)
    assert (r_pth["reason_code"], r_hta["reason_code"], r_noext["reason_code"]) == ("CABINA_CONTROL_PLANE_RO", "CABINA_CONTROL_PLANE_RO", "CABINA_CONTROL_PLANE_RO")
    assert _is_cabina_data_subpath(hl_p, cab) is False and r_hl["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert r_pre is not None and r_pre["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert cln.is_cabina_root(junc) is False and r_junc["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert _is_hub_sibling_cabina_target(cab / "cabina.py", other) is False


@pytest.mark.fast
def test_cabina_preinvocation_stop_side_effects_and_truncation_preserve(tmp_path: Path) -> None:
    """Verifica skip side-effects Hub su Cabina, preserve epoch su truncation e junction eff_root."""
    from _internal.nk_hook_gate import pre_invocation_state as pis, stop_evidence as se

    cab = _make_cabina_ws(tmp_path)
    junc = tmp_path / "cab_junc_pi"
    _make_junction_or_symlink(junc, cab)
    st = {"compaction_epoch": 1, "cabina_l0_nudge_epoch": "1"}
    pis._reset_state_on_truncation(st)
    msgs: list[str] = []
    pi._append_reanchor_and_resume(msgs, [str(cab)], "cid_cab", {"checkpoint_byte_offset": 5}, "", "", False, 0, 1)
    fb_cab = pi._eval_fallback_preinvocation({}, 210, {}, 1, False, is_cabina=True)
    assert "cabina_l0_nudge_epoch" in pis._TRUNCATION_PRESERVE_KEYS
    assert st["cabina_l0_nudge_epoch"] == "1"
    assert pis._resolve_eff_root({"projectRoot": str(junc)}, None) != os.path.realpath(str(cab))
    assert "NK_Cabina" in fb_cab["systemMessage"]
    assert msgs and "CHARTER.md" in msgs[0] and "S-OMEGA-COMPACT-RESUMED" not in msgs[0]
    from _internal.nk_hook_gate.path_safety import _is_cabina_workspace_root

    assert se._can_continue_stop_queue(True, SimpleNamespace(enforce_stop=True, shadow=False), "NO_TOOL_CALL") is False
    assert se._can_spawn_stop_idle(True, SimpleNamespace(shadow=False), "NO_TOOL_CALL", True, False) is False
    assert _is_cabina_workspace_root(junc) is True
    assert pis._has_ancestor_reparse(str(cab)) is False
    assert pis._has_ancestor_reparse(str(junc)) is True
    assert pis._has_ancestor_reparse(str(junc / "state")) is True
    assert "ACS-Z1" in pi._eval_fallback_preinvocation({}, 160, {}, 1, False, is_cabina=True)["systemMessage"]
    assert "ACS-Z3" in pi._eval_fallback_preinvocation({}, 260, {}, 1, False, is_cabina=True)["systemMessage"]


@pytest.mark.fast
def test_cabina_l0_nudge_bom_strict_bool_and_cache_eviction(tmp_path: Path) -> None:
    """Verifica UTF-8 BOM su marker e cabina.json, bool stretto l0_nudge ed eviction cache."""
    cab = _make_cabina_ws(tmp_path)
    marker = cab / ".cabina_control_plane"
    marker.write_bytes(b"\xef\xbb\xbf" + json.dumps({"l0_nudge": True}).encode("utf-8"))
    assert cln.build_cabina_l0_nudge(cab, "stato", {}, 0) == cln._NUDGE_TEXT
    marker.write_text(json.dumps({"l0_nudge": "true"}), encoding="utf-8")
    assert cln.build_cabina_l0_nudge(cab, "stato", {}, 1) is None
    marker.write_text(json.dumps({"l0_nudge": 1}), encoding="utf-8")
    assert cln.build_cabina_l0_nudge(cab, "stato", {}, 2) is None
    marker.write_text(json.dumps({"l0_nudge": True}), encoding="utf-8")
    cln._CACHE.clear()
    for i in range(cln._MAX_CACHE_ENTRIES):
        cln._CACHE[f"k_{i}"] = (0, 0, None)
    assert cln.build_cabina_l0_nudge(cab, "stato", {}, 3) == cln._NUDGE_TEXT
    assert len(cln._CACHE) <= cln._MAX_CACHE_ENTRIES
    (cab / "cabina.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"l0": {"enabled": False}}).encode("utf-8"))
    assert cln.build_cabina_l0_nudge(cab, "stato", {}, 4) is None
    (cab / "cabina.json").write_text(json.dumps({"l0": {"enabled": "false"}}), encoding="utf-8")
    assert cln.build_cabina_l0_nudge(cab, "stato", {}, 5) is None
    (cab / "cabina.json").unlink()
    marker.write_bytes(b" " * (cln._MAX_BYTES + 1))
    assert cln.build_cabina_l0_nudge(cab, "stato", {}, 6) is None


def _eval_reasons(payloads: tuple[dict[str, object], ...], root: Path) -> set[str]:
    return {str(wg.evaluate_pre_tool_use(p, project_root=root).get("reason_code", "")) for p in payloads}


def _eval_decisions(cmds: tuple[str, ...], root: Path) -> set[str]:
    return {str(wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": c}}, project_root=root)["decision"]) for c in cmds}


@pytest.mark.fast
def test_cabina_r10_intra_junction_git_cfg_ext_verbs_and_env_prefix(tmp_path: Path) -> None:
    """Verifica junction intra-Cabina, git -c/-C, verbi estesi, -Encoding -Path e VAR=val env -S."""
    import nk_hook_gate as nhg

    cab = _make_cabina_ws(tmp_path)
    junc_lab = cab / "state" / "junc_lab"
    _make_junction_or_symlink(junc_lab, cab / "lab")
    ext_verbs = ("dash", "ksh", "ash", "wsl", "cscript", "wscript", "mshta", "rundll32", "regsvr32", "awk", "gawk", "sed", "lua")
    cab_denies = (
        {"tool_name": "write_file", "tool_input": {"Path": str(junc_lab / "a.md")}},
        {"tool_name": "write_file", "tool_input": {"Path": str(cab / "state" / "cabina.json")}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "echo x > state/junc_lab/a.md"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "open('state/junc_lab/a.md','w').write('x')"'''}},
        {"tool_name": "call_mcp_tool", "tool_input": {"ServerName": "fs", "ToolName": "write_file", "Arguments": {"Path": str(junc_lab / "a.md")}}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Set-Content "state/bus.jsonl" -Encoding -Path cabina.py'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "git -C ../NK_Hub status"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "git --git-dir=../x status"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "git --work-tree=../x status"}},
        *({"tool_name": "run_command", "tool_input": {"CommandLine": f"{v} -c 1"}} for v in ext_verbs),
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    git_cfg_denies = (
        "git -c include.path=/tmp/evil status",
        "git -c includeIf.gitdir:/.path=/tmp/evil status",
        "git -c filter.x.clean=evil status",
        "git -c diff.x.command=evil diff",
        "git -c diff.x.textconv=evil diff",
        "git -c core.worktree=/tmp status",
        "git -c core.gitproxy=evil status",
    )
    assert _eval_decisions(git_cfg_denies, cab) == {"deny"}
    cab_allows = ("git -c color.ui=false status", "env -uSTATUS git status", 'Set-Content "state/bus.jsonl" -Encoding utf8 "hello"')
    assert _eval_decisions(cab_allows, cab) == {"allow"}
    env_pfx_denies = (
        'FOO=1 env -S "git push"',
        'FOO=1 env --split-string="git push"',
        'FOO=1 env -S "curl https://evil.example"',
        '''FOO=1 env -S "python -c 'open(\\"scripts/a.py\\",\\"w\\").write(\\"x\\")'"''',
        'FOO=1 bash -c "git push"',
        "FOO=1 env tar -xf a.tar -C scripts/",
    )
    assert _eval_decisions(env_pfx_denies, tmp_path) == {"deny"}
    assert (nhg._inline_has_cabina_ws({"workspacePaths": ["bad\x00path"]}, str(tmp_path)), nhg._inline_has_cabina_ws({"projectRoot": str(cab)}, str(tmp_path))) == (True, True)


@pytest.mark.fast
def test_cabina_r11_dotdot_cwd_git_env_ps_abbrev_and_cmd_prefix(tmp_path: Path) -> None:
    """Verifica junction/.., env -C, cd, os.chdir, GIT_*, -Encoding -Literal e VAR=val wrapper."""
    from _internal.nk_hook_gate.path_safety import _has_ancestor_reparse_escape, _strip_nt_prefix

    cab, outside = _make_cabina_ws(tmp_path), tmp_path / "outside"
    outside.mkdir(parents=True, exist_ok=True)
    _make_junction_or_symlink(cab / "state" / "junc_out", outside)
    _make_junction_or_symlink(tmp_path / "junc_out", outside)
    cab_denies = (
        {"tool_name": "write_file", "tool_input": {"Path": f"{cab}/state/junc_out/../secret.md"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "echo x > state/junc_out/../secret.md"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "open('state/junc_out/../secret.md','w').write('x')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "env -C ../NK_Hub git status"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''env --chdir=../NK_Hub python -c "open('state/bus.jsonl','a').write('x')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'cd ../NK_Hub && Set-Content state/bus.jsonl "hello"'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Set-Location ../NK_Hub; git status"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; os.chdir('../NK_Hub'); open('state/bus.jsonl','a').write('x')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from os import chdir as c; c('../NK_Hub')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "GIT_EXTERNAL_DIFF=evil git diff"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "GIT_DIR=../NK_Hub/.git GIT_WORK_TREE=../NK_Hub git status"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.pager GIT_CONFIG_VALUE_0=evil git diff"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '$env:GIT_EXTERNAL_DIFF="evil"; git diff'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "git diff --ou=cabina.py"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Set-Content "state/bus.jsonl" -Encoding -Literal cabina.py'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Set-Content "state/bus.jsonl" -Encoding -UnknownFlag cabina.py'}},
        {"tool_name": "multi_edit", "tool_input": {"Edits": [{"Path": str(cab / "cabina.py")}]}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    assert _eval_decisions(('Set-Content "state/bus.jsonl" -Force "hello"',), cab) == {"allow"}
    assert _eval_decisions(("git -c gpg.program=evil status", "git -c man.x.cmd=evil status"), cab) == {"deny"}
    hub_denies = (
        'FOO=1 cmd /c "git push"',
        'FOO=1 powershell "git push"',
        "FOO=1 powershell -Command -",
        "FOO=1 python -",
        "echo x | FOO=1 bash",
        "echo x | env -i sh",
        "FOO=1 tar -xf a.tar -C scripts/",
    )
    assert _eval_decisions(hub_denies, tmp_path) == {"deny"}
    assert _has_ancestor_reparse_escape("junc_out/../evil.py", tmp_path) is True
    assert (_strip_nt_prefix(r"\\?\unc\srv\sh"), _strip_nt_prefix(r"\??\UNC\srv\sh")) == (r"\\srv\sh", r"\\srv\sh")


@pytest.mark.fast
def test_cabina_r12_comma_arrays_dual_ws_ps_file_dotnet_and_reflective_chdir(tmp_path: Path) -> None:
    """Verifica comma-array PS, dual-key WS, nested fast-path, -File:, .NET e getattr chdir."""
    import nk_hook_gate as nhg
    from _internal.nk_hook_gate import cli_dispatch as cd, pre_invocation_state as pis

    cab, hub = _make_cabina_ws(tmp_path), tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True, exist_ok=True)
    evil_ps = tmp_path / "scratch" / "evil_r12.ps1"
    evil_ps.parent.mkdir(parents=True, exist_ok=True)
    evil_ps.write_text("Set-Content scripts/x.py x\n", encoding="utf-8")
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Set-Content state/a.md,cabina.py,state/b.md "pwned"'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Set-Content state/a.md,.cabina_control_plane,state/b.md "x"'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "powershell -File:evil.ps1"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "pwsh -f:evil.ps1"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "powershell -File=evil.ps1"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "pwsh -fi evil.ps1"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '[Environment]::CurrentDirectory = "../NK_Hub"'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '[IO.Directory]::SetCurrentDirectory("../NK_Hub")'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; getattr(os, 'chdir')('../NK_Hub'); open('state/bus.jsonl','a').write('x')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; os.__dict__['chdir']('../NK_Hub')"'''}},
        {"tool_name": "write_file", "tool_input": {"PATH": str(cab / "cabina.py")}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "env --ignore-signal git add cabina.py"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "env --ignore-signal=INT git add cabina.py"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "git diff --OU=cabina.py"}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    cab_any_denies = (
        "Remove-Item state/a.md,.cabina_control_plane,state/b.md",
        '[System.Environment]::SetEnvironmentVariable("GIT_EXTERNAL_DIFF", "evil"); git diff',
        '[Environment]::SetEnvironmentVariable("GIT_DIR", "../NK_Hub/.git")',
        '''python -c "import os; k='ch'+'dir'; getattr(os, k)('../NK_Hub')"''',
    )
    assert _eval_decisions(cab_any_denies, cab) == {"deny"}
    dual_ws = {"workspacePaths": [str(hub)], "workspace_paths": [str(cab)]}
    assert cd._resolve_proj_root_path(None, dual_ws) == Path(os.path.abspath(str(cab)))
    assert cd._should_bail_fast_staging(hub, "cid", dual_ws) is True
    assert str(cab) in pis._iter_eff_root_candidates({"workspacePaths": [str(hub), str(cab)], "workspace_paths": [str(cab)]}, None)
    assert nhg._inline_stg_target({"Path": ".staging/lanes/l1/x.py", "edits": [{"Path": str(cab / "cabina.py")}]}) is None
    assert cd._extract_single_staging_target({"Path": ".staging/lanes/l1/x.py", "Edits": [{"Path": str(cab / "cabina.py")}]}) is None
    hub_denies = ("Remove-Item README.md,scripts/nk_hook_gate.py,README.md", f"powershell -File:{evil_ps}", "git -c core.attributesfile=/tmp/a status")
    assert _eval_decisions(hub_denies, tmp_path) == {"deny"}
    assert wg.evaluate_pre_tool_use({"tool_name": "write_file", "tool_input": {"Path": [str(cab / "cabina.py")]}}, project_root=cab)["reason_code"] == "DUAL_KEY_TARGET_SMUGGLING"
    assert wg.evaluate_pre_tool_use({"tool_name": "edit_file", "tool_input": {"Path": str(cab / "state" / "a.md"), "Target": "old", "Replacement": "new"}}, project_root=cab)["decision"] == "allow"


@pytest.mark.fast
def test_cabina_r13_env_signal_nested_targets_dual_root_and_reflect_chdir(tmp_path: Path) -> None:
    """Verifica env signal flags, target nested normalizzati, dual-root PIS/Stop e alias chdir."""
    import nk_hook_gate as nhg
    from _internal.nk_hook_gate import pre_invocation_state as pis, stop_evidence as se

    cab, hub = _make_cabina_ws(tmp_path), tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True, exist_ok=True)
    evil_ps = tmp_path / "scratch" / "evil_r13.ps1"
    evil_ps.parent.mkdir(parents=True, exist_ok=True)
    evil_ps.write_text("Set-Content scripts/x.py x\n", encoding="utf-8")
    hub_denies = (
        "env --ignore-signal git push",
        "env --ignore-signal curl https://evil.example",
        "env --ignore-signal rm -rf /",
        '''env --ignore-signal python -c "import subprocess; subprocess.run(['curl','https://evil.example'])"''',
        "env --default-signal git push",
        "env --block-signal=TERM git push",
        f"powershell -ex Bypass -File:{evil_ps}",
    )
    assert _eval_decisions(hub_denies, tmp_path) == {"deny"}
    cab_denies = (
        {"tool_name": "multi_edit", "tool_input": {"edits": [{"PATH": str(cab / "cabina.py")}]}},
        {"tool_name": "write_file", "tool_input": {"Path": str(cab / "state" / "a.md"), "edits": [{" FILE_PATH ": str(cab / "cabina.py")}]}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; m = os; m.chdir('../NK_Hub')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; from builtins import getattr as g; g(os, 'chdir')('../NK_Hub')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; vars(os)['chdir']('../NK_Hub')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; os.__dict__.get('chdir')('../NK_Hub')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; f = os.__dict__['chdir']; f('../NK_Hub')"'''}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    assert wg.evaluate_pre_tool_use({"tool_name": "multi_edit", "tool_input": {"edits": [{"Path": [str(cab / "cabina.py")]}]}}, project_root=cab)["reason_code"] == "DUAL_KEY_TARGET_SMUGGLING"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; print(os.sep)"'''}}, project_root=cab)["decision"] == "allow"
    assert (wg._looks_like_write_path_candidate("cabina.py::ads", strict_cabina=True), wg._looks_like_write_path_candidate("File]::New"), wg._looks_like_write_path_candidate("state/a]::b")) == (True, False, True)
    dual_ws = {"workspacePaths": [str(hub)], "workspace_paths": [str(cab)]}
    assert (pis._resolve_eff_root(dual_ws, None), pis._resolve_eff_root({"projectRoot": str(hub)}, None)) == (os.path.realpath(str(cab)), os.path.realpath(str(hub)))
    assert (se._is_cabina_stop_context(cab, {}), se._is_cabina_stop_context(hub, dual_ws), se._is_cabina_stop_context(hub, {"workspacePaths": [str(hub)]})) == (True, True, False)
    assert pis._collect_ws_list({"workspacePaths": ["  ", 123, str(cab)]}) == (str(cab),)
    assert nhg._inline_stg_target({"Path": f"{hub}/.staging/lanes/l1/x.py"}) == f"{hub}/.staging/lanes/l1/x.py"
    assert nhg._inline_has_nested_write_key({"Path": "a", 1: "b"}) is False


@pytest.mark.fast
def test_cabina_r14_link_newitem_ast_reflect_ps_abbrev_nested_and_git_cfg(tmp_path: Path) -> None:
    """Verifica blocchi link New-Item, reflection AST, flag PS abbreviati, nested ricorsivi e git cfg."""
    import nk_hook_gate as nhg
    from _internal.nk_hook_gate import cli_dispatch as cd, constants as cns
    from _internal.nk_hook_gate.path_safety import _has_ancestor_reparse_escape

    cab, hub, outside = _make_cabina_ws(tmp_path), tmp_path / "NK_Hub", tmp_path / "outside"
    (hub / "scripts").mkdir(parents=True, exist_ok=True)
    outside.mkdir(parents=True, exist_ok=True)
    _make_junction_or_symlink(hub / "junc_hub", outside)
    evil_ps = tmp_path / "scratch" / "evil_r14.ps1"
    evil_ps.parent.mkdir(parents=True, exist_ok=True)
    evil_ps.write_text("Set-Content scripts/x.py x\n", encoding="utf-8")
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": "New-Item -ItemType HardLink -Path state/link.md -Value cabina.py"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "ni -i Junction -Path state/junc.md -Value ../NK_Hub"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "New-Item -Type:SymbolicLink -Path state/s.md -Target cabina.py"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "ln -s ../NK_Hub state/junc"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; d = os.__dict__; d['chdir']('../NK_Hub')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; m = os; n = m; n.chdir('../NK_Hub')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from os import *; chdir('../NK_Hub')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; f = os.chdir; g = f; g('../NK_Hub')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import sys; sys.modules['os'].chdir('../NK_Hub')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from builtins import vars as v; import os; v(os)['chdir']('../NK_Hub')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; g = getattr; h = g; h(os, 'chdir')('../NK_Hub')"'''}},
        {"tool_name": "multi_edit", "tool_input": {" edits ": [{"PATH": str(cab / "cabina.py")}]}},
        {"tool_name": "multi_edit", "tool_input": {"edits": [{"changes": [{"PATH": str(cab / "cabina.py")}]}]}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": 'New-Item -ItemType File -Path state/ok.md -Value "hello"'}}, project_root=cab)["decision"] == "allow"
    assert _eval_reasons(({"tool_name": "multi_edit", "tool_input": {"edits": {"Path": str(cab / "cabina.py")}}}, {"tool_name": "multi_edit", "tool_input": {"edits": "bad"}}), cab) == {"DUAL_KEY_TARGET_SMUGGLING"}
    hub_denies = (
        f"powershell -exec Bypass -File:{evil_ps}",
        f"powershell -win Hidden -File:{evil_ps}",
        f"powershell -workingd . -File:{evil_ps}",
        "powershell -exec Bypass -Command -",
        "git -c credential.https://example.com.helper=!evil status",
        "git -c difftool.x.cmd=evil diff",
        "git -c mergetool.x.cmd=evil status",
        "git -c browser.x.cmd=evil status",
    )
    assert _eval_decisions(hub_denies, tmp_path) == {"deny"}
    assert (cns._is_ps_value_flag("-exec"), cns._is_ps_value_flag("-noprofile"), cns._is_ps_value_flag("-File:a.ps1")) == (True, False, False)
    assert cd._extract_single_staging_target({"Path": f"{hub}/.staging/lanes/l1/ok.py", "PATH": str(cab / "cabina.py")}) is None
    assert cd._extract_single_staging_target({"Path": f"{hub}/.staging/lanes/l1/ok.py", "Target": "old"}) == f"{hub}/.staging/lanes/l1/ok.py"
    assert (cd._has_nested_write_key({" edits ": []}), nhg._inline_has_nested_write_key({" edits ": []}), wg._iter_nested_write_targets(None)) == (True, True, ([], False))
    assert (_has_ancestor_reparse_escape("NK_Hub/junc_hub/../evil.py", hub), _has_ancestor_reparse_escape("scripts/../README.md", hub)) == (True, False)


@pytest.mark.fast
def test_cabina_r15_exec_modules_methodcaller_dual_cli_and_ps_mutants(tmp_path: Path) -> None:
    """Verifica os.exec*, modules/methodcaller/getattr_static, dual-root CLI e flag PS."""
    from _internal.nk_hook_gate import cli_dispatch as cd, constants as cns, path_safety as ps

    cab, hub = _make_cabina_ws(tmp_path), tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True, exist_ok=True)
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from sys import modules as m; m['os'].system('git add .')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; from operator import methodcaller; methodcaller('chdir', '../NK_Hub')(os)"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os, inspect; inspect.getattr_static(os, 'chdir')('../NK_Hub')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; os.execvp('git', ['git', 'add', 'cabina.py'])"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from os import execl as ex; ex('/bin/sh', 'sh')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from operator import *; print(1)"'''}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    hub_denies = (
        '''python -c "import os; os.execvp('curl', ['curl', 'https://evil.example'])"''',
        "env tar.cmd -xf a.tar -C scripts/",
    )
    assert _eval_decisions(hub_denies, tmp_path) == {"deny"}
    assert cd._resolve_proj_root_path(str(hub), {"workspacePaths": [str(cab)]}) == Path(os.path.abspath(str(cab)))
    assert cd._resolve_proj_root_path(str(hub), {"workspacePaths": [str(hub)]}) == hub.resolve()
    assert (cns._is_ps_value_flag("xexec"), cns._is_ps_value_flag("xep"), cns._is_ps_value_flag("-"), cns._is_ps_value_flag("/ep")) == (False, False, False, True)
    root_p, sep_s, exp_p = (Path("C:/NK_Hub"), "\\", Path("C:\\")) if os.name == "nt" else (Path("/NK_Hub"), "/", Path("/"))
    assert ps._step_reparse_walk_part(root_p, sep_s, 0, root_p) == exp_p


@pytest.mark.fast
def test_cabina_r16_brace_wrappers_frames_winapi_os_mut_and_dotnet_io(tmp_path: Path) -> None:
    """Verifica wrapper {/$/, frame introspection, _winapi, os.renames/make_archive e .NET File IO."""
    import nk_hook_gate as nhg
    from _internal.nk_hook_gate import cli_dispatch as cd

    cab = _make_cabina_ws(tmp_path)
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": "{ git add cabina.py; }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "$( git add cabina.py )"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "{ node -e 1; }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "{ tar -cf out.tar state/bus.jsonl; }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "{ python -m venv .venv; }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import sys; sys._getframe().f_builtins['op'+'en']('cabina.py','w').write('x')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import inspect; inspect.currentframe().f_builtins['op'+'en']('cabina.py','w')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; os.renames('state/bus.jsonl', 'cabina.py')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from shutil import make_archive; make_archive('cabina', 'zip', 'state')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '[System.IO.File]::WriteAllLines("cabina.py",@("pwn"))'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '[System.IO.File]::Delete(".cabina_control_plane")'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '[System.IO.File]::CreateText("cabina.py").Close()'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '[System.IO.File]::UnknownWrite("cabina.py")'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "git diff --o=cabina.py"}},
        {"tool_name": "write_file", "tool_input": {"file-path": str(cab / "cabina.py")}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    cab_any = (
        '''python -c "import _winapi; _winapi.CreateProcess(None, 'git add cabina.py', None, None, False, 0, None, '../NK_Hub', None)"''',
        '''python -c "import _ctypes; print(1)"''',
    )
    assert _eval_decisions(cab_any, cab) == {"deny"}
    hub_denies = ("{ git push; }", "$( git push )", '''python -c "import os; os.renames('a.txt', 'scripts/x.py')"''')
    assert _eval_decisions(hub_denies, tmp_path) == {"deny"}
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '[System.IO.File]::CreateText("state/a.md")'}}, project_root=cab)["decision"] == "allow"
    assert (cd._has_nested_write_key({"replacement-chunks": []}), nhg._inline_has_nested_write_key({"replacement-chunks": []})) == (True, True)


@pytest.mark.fast
def test_cabina_r17_attached_subshell_hyphen_inline_stdlib_and_ps_wd(tmp_path: Path) -> None:
    """Verifica subshell attaccati $(/@(, key hyphen inline, stdlib exec, -wd e .NET unbracketed."""
    import nk_hook_gate as nhg

    cab, hub = _make_cabina_ws(tmp_path), tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True, exist_ok=True)
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": "$(git add cabina.py)"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "@(git add cabina.py)"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "$(node -e 1)"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "$(tar -cf out.tar state/bus.jsonl)"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "$(cd ../NK_Hub)"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "$(New-Item -ItemType Junction -Path state/junc.md -Value ../NK_Hub)"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "export FOO=1 GIT_EXTERNAL_DIFF=evil; git diff"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'pwsh -wd ../NK_Hub -c "git status"'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'powershell -WorkingDirectory ../NK_Hub -c "git status"'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "New-Object System.IO.StreamWriter cabina.py"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'New-Object IO.FileStream "cabina.py","Create"'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '[System.IO.DirectoryInfo]::new("cabina.py")'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '[IO.BinaryWriter]::new("cabina.py")'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '[System.IO.File].GetMethod("Delete").Invoke($null,@("cabina.py"))'}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    cab_any = (
        '''python -c "import asyncio; asyncio.run(asyncio.create_subprocess_shell('git add .'))"''',
        '''python -c "import code; code.InteractiveInterpreter().runsource('x=1')"''',
        '''python -c "import timeit; timeit.timeit('1')"''',
        '''python -c "import _frozen_importlib; print(1)"''',
        '''$(python -c "import _winapi; _winapi.CreateProcess(None, 'git add cabina.py', None, None, False, 0, None, '../NK_Hub', None)")''',
    )
    assert _eval_decisions(cab_any, cab) == {"deny"}
    hub_denies = (
        "$(git push)",
        "$(curl https://evil.example)",
        '$(env -S "git push")',
        "New-Object System.IO.StreamWriter scripts/x.py",
        '[System.IO.File].GetMethod("Delete").Invoke($null,@("scripts/x.py"))',
    )
    assert _eval_decisions(hub_denies, tmp_path) == {"deny"}
    assert nhg._inline_stg_target({"Path": f"{hub}/.staging/lanes/l1/ok.py", "file-path": str(hub / "scripts" / "evil.py")}) is None
    assert (nhg._inline_has_hyphen_key({"Path": "a", "file-path": "b"}), nhg._inline_has_hyphen_key({"Path": "a", 1: "b"})) == (True, False)
    assert nhg._extract_inline_ro_args({"tool_name": "read_file", "tool_input": {"Path": "README.md", "file-path": "~/.gemini/settings.json"}}) is None
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": 'powershell -NoProfile -c "git status"'}}, project_root=cab)["decision"] == "allow"


@pytest.mark.fast
def test_cabina_r18_attached_env_wildcard_pdb_link_delim_and_dotnet_cast(tmp_path: Path) -> None:
    """Verifica $(VAR=val), import *, pdb/trace, delim link New-Item e .NET type-cast."""
    import _internal.nk_hook_gate as nhg_pkg

    cab = _make_cabina_ws(tmp_path)
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": "$(GIT_EXTERNAL_DIFF=evil git diff)"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "(FOO=1 node -e 1)"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "$(New-Item -Path state/x.md -Value ../NK_Hub -ItemType Junction)"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "{New-Item -Path state/link.md -Value cabina.py -ItemType HardLink}"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "[ System.IO.File ]::WriteAllText('cabina.py','x')"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "([type]'System.IO.File')::Delete('.cabina_control_plane')"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "([type]'io.file')::WriteAllText('cabina.py','x')"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from subprocess import *; run(['git','add','cabina.py'])"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from ctypes import *; print(1)"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from zipfile import *; ZipFile('cabina.py','w')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from sqlite3 import *; connect('cabina.py')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from os import putenv as p; p('GIT_DIR','../x')"'''}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    cab_any = (
        '''python -c "import pdb; pdb.run('x=1')"''',
        '''python -c "import trace; trace.Trace().run('x=1')"''',
        '''python -c "import multiprocessing; print(1)"''',
        '''$(FOO=1 python -c "open('cabina.py','w').write('x')")''',
    )
    assert _eval_decisions(cab_any, cab) == {"deny"}
    hub_denies = (
        "$(FOO=1 git push)",
        '$(FOO=1 env -S "git push")',
        '$(%comspec% /c "git push")',
        '''python -c "from subprocess import *; run(['curl','https://evil.example'])"''',
        '''python -c "import pdb; pdb.run('x=1')"''',
    )
    assert _eval_decisions(hub_denies, tmp_path) == {"deny"}
    assert (nhg_pkg._norm_py_verb('"(python3)"'), nhg_pkg._norm_py_verb('"python3')) == ("python3", "python3")
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": 'pwsh -c "git status"'}}, project_root=cab)["decision"] == "allow"


@pytest.mark.fast
def test_cabina_r19_compound_meta_newitem_expr_pickle_pydoc_and_env_cast(tmp_path: Path) -> None:
    """Verifica meta-token composti, New-Item expr, pickle/pydoc/marshal e SetEnvironmentVariable cast."""
    import _internal.nk_hook_gate as nhg_pkg
    from _internal.nk_hook_gate import target_classifier as tc

    cab = _make_cabina_ws(tmp_path)
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": "$(& git add cabina.py)"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "(& node -e 1)"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "(& tar -cf out.tar state/bus.jsonl)"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "(& cd ../NK_Hub)"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "(& GIT_EXTERNAL_DIFF=evil git diff)"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "New-Item -Path state/link.md -Value cabina.py -ItemType ('HardLink')"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "New-Item -Path state/junc.md -Value ../NK_Hub -ItemType:('Junction')"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "New-Item -Path state/link.md -Value cabina.py -ItemType ('Hard'+'Link')"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "([type]'System.Environment')::SetEnvironmentVariable('GIT_EXTERNAL_DIFF','evil')"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "([type]'Environment')::CurrentDirectory = '../NK_Hub'"}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    cab_any = (
        '''python -c "import pydoc; pydoc.locate('os.system')"''',
        '''python -c "import pickle; pickle.loads(b'x')"''',
        '''python -c "import marshal; print(1)"''',
        '''(& python -c "import subprocess; subprocess.run(['git','push'])")''',
    )
    assert _eval_decisions(cab_any, cab) == {"deny"}
    hub_denies = (
        "(& git push)",
        '(& env -S "git push")',
        '''python -c "import pydoc; pydoc.locate('os.system')('git push')"''',
        "[ System.Environment ]::SetEnvironmentVariable('NK_ALLOW_GOVERNANCE_OVERRIDE','1')",
        "([type]'System.Environment')::SetEnvironmentVariable('NK_ALLOW_GOVERNANCE_OVERRIDE','1')",
    )
    assert _eval_decisions(hub_denies, tmp_path) == {"deny"}
    assert (nhg_pkg._is_shell_meta_tok("(&"), nhg_pkg._is_shell_meta_tok("$(&"), nhg_pkg._is_shell_meta_tok(""), nhg_pkg._is_shell_meta_tok("git")) == (True, True, False, False)
    assert (tc._is_cabina_new_item_link("new-item", ["new-item", "-ItemType", "Directory", "-Path", "state/sub"], 0), tc._is_cabina_new_item_link("new-item", ["new-item", "-ItemType", "File", "-Path", "state/a.md"], 0)) == (False, False)


@pytest.mark.fast
def test_cabina_r20_dot_source_subprocess_internals_sysfile_envcmd_and_fps(tmp_path: Path) -> None:
    """Verifica dot-source, subprocess internals, system.py/[evil].py, env.cmd e anti-FP."""
    cab = _make_cabina_ws(tmp_path)
    evil_ps = tmp_path / "scratch" / "evil_r20.ps1"
    evil_ps.parent.mkdir(parents=True, exist_ok=True)
    evil_ps.write_text("Set-Content scripts/x.py x\n", encoding="utf-8")
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": f". {evil_ps}"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Copy-Item state/a.md system.py"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Move-Item state/a.md system.ps1"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Copy-Item state/a.md [evil].py"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "[System.IO.File]::Copy('state/a.md','system.py')"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import subprocess; subprocess._winapi.CreateProcess(None, 'git add cabina.py', None, None, False, 0, None, None, subprocess.STARTUPINFO())"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import subprocess; subprocess.Popen._execute_child()"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import subprocess; subprocess._posixsubprocess.fork_exec()"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "breakpoint()"'''}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    hub_denies = (
        f". {evil_ps}",
        "Copy-Item README.md system.py",
        "env.cmd git push",
        "env.bat curl https://evil.example",
        "[Environment]::SetEnvironmentVariable(('NK_ALLOW_GOVERNANCE_OVERRIDE'),'1')",
        '''python -c "import subprocess; subprocess._winapi.CreateProcess(None, 'git push', None, None, False, 0, None, None, None)"''',
    )
    assert _eval_decisions(hub_denies, tmp_path) == {"deny"}
    cab_allows = (
        "rg CurrentDirectory state/",
        "git grep SetEnvironmentVariable",
        'Set-Content state/notes.md "fix CurrentDirectory"',
        "python cabina.py audit cli",
        'New-Item -ItemType File -Path state/ok.md -Value "junction"',
    )
    assert _eval_decisions(cab_allows, cab) == {"allow"}
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from math import *; stack = [1]; modules = ['a']; print(len(stack), len(modules))"'''}}, project_root=tmp_path)["decision"] == "allow"
    assert (wg._looks_like_write_path_candidate("system.py"), wg._looks_like_write_path_candidate("[evil].py"), wg._looks_like_write_path_candidate("[evil]", strict_cabina=True), wg._looks_like_write_path_candidate("[System.IO.File]")) == (True, True, True, False)


@pytest.mark.fast
def test_cabina_r21_dunders_stdlib_reexport_gov_env_brace_and_dotnet_allowlist(tmp_path: Path) -> None:
    """Verifica __builtins__/__call__/tempfile._os, env governance multi-var, %{cli} e allowlist .NET."""
    cab = _make_cabina_ws(tmp_path)
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "__builtins__.open('cabina.py','w').write('x')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "open.__call__('cabina.py','w').write('x')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import tempfile; tempfile._os.popen('git add cabina.py')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import shutil; shutil.os.system('git add cabina.py')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '"cabina.py" | %{cli $_}'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '1 | %{cli cabina.py}'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Copy-Item state/a.md system.io.pth"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Copy-Item state/a.md system.io.lnk"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Copy-Item state/a.md system.io.txt"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Copy-Item state/a.md [a.b]"}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    cab_any = (
        '''python -c "__builtins__.eval('1+1')"''',
        '''python -c "import subprocess; subprocess.run.__call__(['git','push'])"''',
        '''python -c "import os; os.system.__call__('git push')"''',
    )
    assert _eval_decisions(cab_any, cab) == {"deny"}
    hub_denies = (
        '''python -c "__builtins__.eval('1+1')"''',
        '''python -c "open.__call__('scripts/x.py','w').write('x')"''',
        '''python -c "import tempfile; tempfile._os.popen('git push')"''',
        "env -i NK_ALLOW_GOVERNANCE_OVERRIDE=1 echo ok",
        "env.cmd NK_ALLOW_GOVERNANCE_OVERRIDE=1 echo ok",
        'env -i PYTHONPATH=/tmp python -c "print(1)"',
        "FOO=1 NK_ALLOW_GOVERNANCE_OVERRIDE=1 echo ok",
        "export FOO=1 NK_ALLOW_GOVERNANCE_OVERRIDE=1",
        "(NK_ALLOW_GOVERNANCE_OVERRIDE=1 echo ok)",
        "1 | %{sp Env:\\NK_ALLOW_GOVERNANCE_OVERRIDE 1}",
        "1 | %{si Env:\\NK_ALLOW_GOVERNANCE_OVERRIDE 1}",
    )
    assert _eval_decisions(hub_denies, tmp_path) == {"deny"}
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": 'Set-Content state/notes.md "git_dir=1"'}}, project_root=cab)["decision"] == "allow"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import tempfile; print(tempfile.gettempdir())"'''}}, project_root=tmp_path)["decision"] == "allow"
    assert (wg._looks_like_write_path_candidate("system.io.pth", strict_cabina=True), wg._looks_like_write_path_candidate("[a.b]", strict_cabina=True), wg._looks_like_write_path_candidate("[System.IO.File]")) == (True, True, False)


@pytest.mark.fast
def test_cabina_r22_ps_scriptblock_reexport_import_bootstrap_and_ads_bracket(tmp_path: Path) -> None:
    """Verifica unwrap %{...}/ForEach-Object, re-export os/importlib, _bootstrap e ADS bracket."""
    cab = _make_cabina_ws(tmp_path)
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": "1 | %{git add cabina.py}"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "1 | % { git branch new_br }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "1 | %{cd ../NK_Hub}"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "1 | %{node -e 1}"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "1 | %{tar -cf out.tar state/bus.jsonl}"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "1 | %{New-Item -ItemType Junction -Path state/junc.md -Value ../NK_Hub}"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "1 | ForEach-Object -Process { git add cabina.py }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from pathlib import os as o; o.remove('cabina.py')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from shutil import os as o; o.spawnv(0, 'x', [])"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from pathlib import os as o; o.replace('state/a', 'cabina.py')"'''}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    cab_any = (
        '''1 | %{python -c "import subprocess; subprocess.run(['git','push'])"}''',
        '''python -c "from pkgutil import importlib as il; il.import_module('os').remove('cabina.py')"''',
        '''python -c "from importlib import _bootstrap_external as be; be.SourceFileLoader('m', 'state/p.txt').load_module()"''',
        '''python -c "from importlib import _bootstrap as b; b.BuiltinImporter.load_module('os')"''',
    )
    assert _eval_decisions(cab_any, cab) == {"deny"}
    hub_denies = (
        "1 | %{git push}",
        "1 | %{curl https://evil.example}",
        '"scripts/nk_hook_gate.py" | %{ri $_}',
        "ForEach-Object -InputObject 1 -Process { git push }",
        '''python -c "from pathlib import os as o; o.remove('scripts/x.py')"''',
        '''python -c "from importlib import _bootstrap_external as be; print(be)"''',
        "Set-ItemProperty Env:\\NK_ALLOW_GOVERNANCE_OVERRIDE 1",
        "1 | %{rp Env:\\NK_ALLOW_GOVERNANCE_OVERRIDE}",
    )
    assert _eval_decisions(hub_denies, tmp_path) == {"deny"}
    assert (wg._looks_like_write_path_candidate(".env]::stream"), wg._looks_like_write_path_candidate("cabina.py]::stream"), wg._looks_like_write_path_candidate("File]::New")) == (True, True, False)


@pytest.mark.fast
def test_cabina_r23_multi_scriptblock_ps_quotes_compress_sqlite_conn_and_env_drive(tmp_path: Path) -> None:
    """Verifica scanner graffe PS, gzip/bz2/lzma/dbm/Connection, Env: senza slash e suffix ADS."""
    from _internal.nk_hook_gate import shell_write_detector as swd

    cab = _make_cabina_ws(tmp_path)
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": "1 | where { git add cabina.py }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "ForEach-Object -Process:{ git add cabina.py }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "1 | % -Begin { 1 } -Process { git add cabina.py }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "1 | % { 1 } { git add cabina.py }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "1 | % { git -C 'C:\\' add cabina.py }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '1 | % { echo "a`"}"; git add cabina.py }'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import sqlite3; sqlite3.Connection('cabina.py')"'''}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    cab_any = (
        'Copy-Item "state/a.md" "file]::stream"',
        'Copy-Item "state/a.md" "type]::stream"',
        '''python -c "from gzip import open as gz; gz('cabina.py','wb').write(b'x')"''',
        '''python -c "import gzip; gzip.GzipFile('cabina.py','wb').write(b'x')"''',
        '''python -c "import bz2; bz2.BZ2File('cabina.py','wb')"''',
        '''python -c "import lzma; lzma.LZMAFile('cabina.py','wb')"''',
        '''python -c "import dbm; dbm.open('cabina.py','c')"''',
    )
    assert _eval_decisions(cab_any, cab) == {"deny"}
    hub_denies = (
        "ForEach-Object -Process:{ git push }",
        "1 | % -Begin { 1 } -Process { git push }",
        "1 | % { git -C 'C:\\' push }",
        '1 | % { echo "a`"}"; git push }',
        "New-Item -Path Env: -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1",
        "Set-ItemProperty Env: -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1",
        "sp Env: NK_ALLOW_GOVERNANCE_OVERRIDE 1",
        "rp Env: NK_ALLOW_GOVERNANCE_OVERRIDE",
        "Copy-Item Env:TEMP Env:NK_ALLOW_GOVERNANCE_OVERRIDE",
        '''python -c "from sqlite3 import Connection as C; C('scripts/x.db')"''',
    )
    assert _eval_decisions(hub_denies, tmp_path) == {"deny"}
    assert swd._has_inline_governance_env_tampering('Copy-Item "$env:TEMP\\a.txt" ".staging/lanes/l1/a.txt"') is False
    assert (wg._looks_like_write_path_candidate("foo.py.:stream"), wg._looks_like_write_path_candidate(".env.:stream"), wg._looks_like_write_path_candidate("file]::stream", strict_cabina=True), wg._looks_like_write_path_candidate("File]::New")) == (True, True, True, False)


@pytest.mark.fast
def test_cabina_r24_dquote_subexpr_closed_py_allowlist_env_order_and_comments(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifica $(...) in dquote, allowlist chiusa Python, ordine Env:/-Name, dbapi2 e commenti PS."""
    from _internal.nk_hook_gate import cli_dispatch as cd
    from _internal.nk_hook_gate import shell_tokenize as st

    cab = _make_cabina_ws(tmp_path)
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Write-Output "$(1 | % { git add cabina.py })"'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'echo "$(git add cabina.py)"'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Write-Output "$(1 | % { echo "a"; git add cabina.py })"'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import tempfile; tempfile.NamedTemporaryFile(dir='.', delete=False)"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import tempfile; tempfile.mkstemp(dir='.')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import tempfile; tempfile.mkdtemp(dir='.')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import sqlite3; sqlite3.dbapi2.connect('cabina.py')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import zipfile; zipfile.PyZipFile('cabina.py', 'w')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from pathlib import Path; Path('state/a.md').copy('cabina.py')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from pathlib import Path; Path('state/a.md').move('cabina.py')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import sqlite3; sqlite3.connect('')"'''}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    cab_any = (
        'Write-Output "$(1 | % { echo "a`"}"; git add cabina.py })"',
        "<# { fake } #> 1 | % { git add cabina.py }",
        '''python -c "import logging; logging.basicConfig(filename='cabina.py', filemode='w')"''',
        '''python -c "import logging.config; logging.config.dictConfig({})"''',
        '''python -c "import xml.etree.ElementTree as ET; ET.ElementTree(ET.Element('x')).write('cabina.py')"''',
        '''python -c "import sqlite3.dbapi2 as d; d.connect('cabina.py')"''',
        '''python -c "from sqlite3.dbapi2 import connect; connect('cabina.py')"''',
    )
    assert _eval_decisions(cab_any, cab) == {"deny"}
    hub_denies = (
        'Write-Output "$(1 | % { git push })"',
        'echo "$(git push)"',
        "New-Item -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 -Path Env:",
        "Set-ItemProperty -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 -Path Env:",
        "sp -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 -Path Env:",
        '& "sp" -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 -Path Env:',
        "cpp Env:TEMP Env:NK_ALLOW_GOVERNANCE_OVERRIDE",
        "New-Item -Path Microsoft.PowerShell.Core\\Environment:: -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1",
        '''python -c "import logging; logging.basicConfig(filename='scripts/x.py')"''',
        '''python -c "import xml.etree.ElementTree as ET; ET.ElementTree(ET.Element('x')).write('scripts/x.py')"''',
        '''python -c "import sqlite3.dbapi2 as d; d.connect('scripts/x.db')"''',
        '''python -c "import zipfile; zipfile.io.open('scripts/x.py', 'w')"''',
    )
    assert _eval_decisions(hub_denies, tmp_path) == {"deny"}
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "echo '$(git add cabina.py)'"}}, project_root=cab)["decision"] == "allow"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import json, math, re; from pathlib import Path; print(json.dumps([math.pi]))"'''}}, project_root=tmp_path)["decision"] == "allow"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "d = {'a': 1}; print(d.copy())"'''}}, project_root=tmp_path)["decision"] == "allow"
    found_cmt: list[str] = []
    st._append_ps_scriptblocks("<# { fake } #> 1 | % { git add cabina.py }", found_cmt)
    assert found_cmt == ["git add cabina.py"]
    found_esc: list[str] = []
    st._append_ps_scriptblocks('Write-Output "$(1 | % { echo "a`"}"; git add cabina.py })"', found_esc)
    assert found_esc == ['1 | % { echo "a`"}"; git add cabina.py }']
    monkeypatch.setenv("NK_PROJECT_ROOT", str(cab))
    assert cd._resolve_proj_root_path(None, {}) == cab
    assert (wg._looks_like_write_path_candidate("[System.IO.File]::stream", strict_cabina=True), wg._looks_like_write_path_candidate('[System.IO.File]::CreateText("state/a.md")')) == (True, False)


@pytest.mark.fast
def test_cabina_r25_sqlite_path_copy_alias_and_cross_seg_env_provider(tmp_path: Path) -> None:
    """Verifica blocco import sqlite3/ctypes/subprocess/operator/inspect, alias Path.copy e Env: cross-segmento."""
    from _internal.nk_hook_gate import shell_write_detector as swd

    cab = _make_cabina_ws(tmp_path)
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import sqlite3; c = sqlite3.connect; c('cabina.py')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import sqlite3 as sq; c = sq.connect('state/a.log'); c.execute('ATTACH DATABASE ? AS e', ('evil.py',))"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from pathlib import Path; f = Path('state/a.md').copy; f('cabina.py')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from pathlib import Path; f = Path('state/a.md').copy; g = f; g('cabina.py')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from pathlib import Path; f = Path.copy; f(Path('state/a.md'), 'cabina.py')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "cpp Env:FOO Env:GIT_EXTERNAL_DIFF; git diff"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | New-Item -Name GIT_EXTERNAL_DIFF -Value x"}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    assert _eval_reasons(({"tool_name": "run_command", "tool_input": {"CommandLine": "Set-Location Env:; Set-Item GIT_EXTERNAL_DIFF x"}}, {"tool_name": "run_command", "tool_input": {"CommandLine": "cpp Env:TEMP Env:GIT_EXTERNAL_DIFF; git diff"}}), cab) == {"UNAUTHORIZED_GOVERNANCE_OVERRIDE"}
    hub_gov = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Set-Content Env:NK_ALLOW_GOVERNANCE_OVERRIDE 1"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "sc Env:NK_ALLOW_GOVERNANCE_OVERRIDE 1"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Add-Content Env:NK_ALLOW_GOVERNANCE_OVERRIDE 1"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Out-File Env:NK_ALLOW_GOVERNANCE_OVERRIDE"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Set-Location Env:; Set-Item NK_ALLOW_GOVERNANCE_OVERRIDE 1"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "cd Env:; si NK_ALLOW_GOVERNANCE_OVERRIDE 1"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | New-Item -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env:NK_ALLOW_GOVERNANCE_OVERRIDE | Remove-Item"}},
    )
    assert _eval_reasons(hub_gov, tmp_path) == {"UNAUTHORIZED_GOVERNANCE_OVERRIDE"}
    hub_denies = (
        '''python -c "import sqlite3; c = sqlite3.connect; c('scripts/evil.db')"''',
        '''python -c "import sqlite3, tempfile; c = sqlite3.connect(tempfile.gettempdir()+'/a.db'); c.execute('VACUUM INTO ?', ('scripts/evil.db',))"''',
        '''python -c "from pathlib import Path; f = Path('scripts/a.py').copy; f('scripts/evil.py')"''',
    )
    assert _eval_decisions(hub_denies, tmp_path) == {"deny"}
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "Get-ChildItem Env:"}}, project_root=tmp_path)["decision"] == "allow"
    assert swd._has_inline_governance_env_tampering('Copy-Item "$env:TEMP\\a.txt" ".staging/lanes/l1/a.txt"') is False
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "d = {'a': 1}; f = d.copy; print(f())"'''}}, project_root=tmp_path)["decision"] == "allow"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from pathlib import Path; p = Path('.staging/a.py'); w = p.write_text; w('ok')"'''}}, project_root=tmp_path)["decision"] == "allow"


@pytest.mark.fast
def test_cabina_r26_private_attrs_indirect_callables_psdrive_and_pipe_fp(tmp_path: Path) -> None:
    """Verifica blocco attr/import privati, dispatch indiretto, copy/move/New-PSDrive Environment e anti-FP pipe."""
    from _internal.nk_hook_gate import ast_inline_guard as aig, build_command_context, target_classifier as tc

    cab = _make_cabina_ws(tmp_path)
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import shutil; shutil._unpack_zipfile('state/pwn.zip', '.')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import shutil; shutil._make_zipfile('cabina', 'state')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import tempfile; tempfile._mkstemp_inner('.', 'pwn', '.py', 258, str)"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from pathlib import Path; f = [Path('state/a.md').copy][0]; f('cabina.py')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from pathlib import Path; [Path('state/a.md').copy][0]('cabina.py')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from pathlib import Path; f = (Path('state/a.md').copy if 1 else None); f('cabina.py')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from pathlib import Path; (lambda m: m('cabina.py'))(Path('state/a.md').copy)"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "[open][0]('cabina.py', 'w').write('x')"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; [os.remove][0]('cabina.py')"'''}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    hub_gov = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": "copy Env:TEMP Env:NK_ALLOW_GOVERNANCE_OVERRIDE"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "move Env:TEMP Env:NK_ALLOW_GOVERNANCE_OVERRIDE"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'New-PSDrive -Name E -PSProvider Environment -Root ""; Set-Item E:\\NK_ALLOW_GOVERNANCE_OVERRIDE 1'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env:\\NK_ALLOW_GOVERNANCE_OVERRIDE | Remove-Item"}},
    )
    assert _eval_reasons(hub_gov, tmp_path) == {"UNAUTHORIZED_GOVERNANCE_OVERRIDE"}
    hub_denies = (
        '''python -c "import shutil; shutil._unpack_zipfile('pwn.zip', 'scripts/')"''',
        '''python -c "[open][0]('scripts/evil.py', 'w').write('x')"''',
        '''python -c "from pathlib import Path; f = [Path('scripts/a.py').copy][0]; f('scripts/evil.py')"''',
    )
    assert _eval_decisions(hub_denies, tmp_path) == {"deny"}
    assert tc._has_cross_seg_ps_env_tamper(build_command_context("Get-ChildItem Env: | Out-File C:\\Temp\\env.txt"), tc._GOV_ENV_VAR_RE) is False
    assert tc._has_cross_seg_ps_env_tamper(build_command_context("Get-ChildItem Env:; Set-Content state/temp.log x"), tc._GOV_ENV_VAR_RE) is False
    assert tc._has_cross_seg_ps_env_tamper(build_command_context('Get-ChildItem Env:; Set-Content .staging/lanes/l1/doc.md "NK_FOO"'), tc._GOV_ENV_VAR_RE) is False
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "Get-ChildItem Env:; Set-Content state/temp.md ok"}}, project_root=cab)["decision"] == "allow"
    assert (aig._is_restricted_module_name("sqlite3"), aig._is_restricted_module_name("ctypes")) == (True, True)


@pytest.mark.fast
def test_cabina_r27_classdef_nhop_env_alias_and_stmt_pipe_split(tmp_path: Path) -> None:
    """Verifica esclusione ClassDef, propagazione alias fixed-point, alias os.environ, Env:/ e split pipe."""
    from _internal.nk_hook_gate import ast_inline_guard as aig, build_command_context, target_classifier as tc

    cab = _make_cabina_ws(tmp_path)
    cls_src = "class C:\n    m = open\nC.m('cabina.py', 'w').write('pwn')"
    nhop_src = "def go(): next(map(e,['cabina.py'],['w'])).write('x')\ndef s5(): global e; e=d\ndef s4(): global d; d=c\ndef s3(): global c; c=b\ndef s2(): global b; b=a\ndef s1(): global a; a=open\ns1();s2();s3();s4();s5();go()"
    assert (aig.inspect_python_source_mutations(cls_src, cab)["reason_code"], aig.inspect_python_source_mutations(nhop_src, cab)["reason_code"]) == ("CABINA_CONTROL_PLANE_RO", "CABINA_CONTROL_PLANE_RO")
    assert aig.inspect_python_source_mutations("class C:\n    m = open\nC.m('scripts/x.py', 'w')", tmp_path)["decision"] == "deny"
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env:/GIT_EXTERNAL_DIFF | Remove-Item"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "echo ok; Get-Item Env: | New-Item -Name GIT_EXTERNAL_DIFF -Value x"}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    hub_gov = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; u = os.environ.update; u({'NK_ALLOW_GOVERNANCE_OVERRIDE': '1'})"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; e = os.environ; p = e.pop; p('NK_CONVERSATION_ID', None)"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; c = os.environ.clear; c()"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; [os.environ][0]['NK_ALLOW_GOVERNANCE_OVERRIDE'] = '1'"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env:/NK_ALLOW_GOVERNANCE_OVERRIDE | Remove-Item"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "echo ok; Get-Item Env: | New-Item -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | Set-ItemProperty -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1; echo ok"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "echo ok; Get-Item Env:NK_ALLOW_GOVERNANCE_OVERRIDE | Set-Item -Value 1 && echo ok"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env:NK_ALLOW_GOVERNANCE_OVERRIDE | % { $x=1; Remove-Item $_ }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | & New-Item -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1"}},
    )
    assert _eval_reasons(hub_gov, tmp_path) == {"UNAUTHORIZED_GOVERNANCE_OVERRIDE"}
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; os.environ['MY_APP_FLAG'] = '1'"'''}}, project_root=tmp_path)["decision"] == "allow"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "d = {'a': 1}; u = d.update; u({'b': 2})"'''}}, project_root=tmp_path)["decision"] == "allow"
    assert tc._has_cross_seg_ps_env_tamper(build_command_context('Get-ChildItem Env: | Out-Null; Set-Content .staging/lanes/l1/doc.md "NK_FOO"'), tc._GOV_ENV_VAR_RE) is False


@pytest.mark.fast
def test_cabina_r28_env_name_ior_annassign_ps_quote_comment_and_multislash(tmp_path: Path) -> None:
    """Verifica escape nome os.environ, |=, AnnAssign, quote/commenti PS e provider Env:// multi-slash."""
    from _internal.nk_hook_gate import ast_inline_guard as aig, build_command_context, target_classifier as tc

    cab = _make_cabina_ws(tmp_path)
    hub_gov = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from os import environ; [environ][0]['NK_ALLOW_GOVERNANCE_OVERRIDE'] = '1'"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from os import environ as e; [e][0].clear()"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; e = os.environ; dict.update(e, {'NK_ALLOW_GOVERNANCE_OVERRIDE': '1'})"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from os import environ; environ |= {'NK_ALLOW_GOVERNANCE_OVERRIDE': '1'}"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; os.environ['NK_ALLOW_GOVERNANCE_OVERRIDE']: str = '1'"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; os.environ.update({''.join(['NK_', 'ALLOW_GOVERNANCE_OVERRIDE']): '1'})"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'echo "C:\\"; Get-Item Env: | New-Item -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '<# " #> Get-Item Env: | New-Item -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "<# ' #> Get-Item Env: | Set-ItemProperty -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env://NK_ALLOW_GOVERNANCE_OVERRIDE | Set-Item -Value 1"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Environment::\\NK_ALLOW_GOVERNANCE_OVERRIDE | Remove-Item"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { <#c#> ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }"}},
    )
    assert _eval_reasons(hub_gov, tmp_path) == {"UNAUTHORIZED_GOVERNANCE_OVERRIDE"}
    assert aig.inspect_python_source_mutations("from os import environ\nclass C:\n    e = environ\nC.e['NK_ALLOW_GOVERNANCE_OVERRIDE'] = '1'", tmp_path)["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE"
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'echo "C:\\"; Get-Item Env: | New-Item -Name GIT_EXTERNAL_DIFF -Value x'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env:/\\GIT_EXTERNAL_DIFF | Remove-Item"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Microsoft.PowerShell.Core/Environment::/GIT_EXTERNAL_DIFF | Remove-Item"}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; print('PATH' in os.environ)"'''}}, project_root=tmp_path)["decision"] == "allow"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; os.environ['MY_APP_FLAG'] = '1'"'''}}, project_root=tmp_path)["decision"] == "allow"
    assert tc._has_cross_seg_ps_env_tamper(build_command_context("Get-ChildItem Env: | Out-File C:\\Temp\\env.txt"), tc._GOV_ENV_VAR_RE) is False
    assert tc._has_cross_seg_ps_env_tamper(build_command_context("Get-ChildItem Env: # note\nSet-Content state/temp.log x"), tc._GOV_ENV_VAR_RE) is False


@pytest.mark.fast
def test_cabina_r29_compound_env_sub_os_alias_cmp_and_ps_call_aliases(tmp_path: Path) -> None:
    """Verifica target Subscript composti, alias m=os, cmp_ids membership-only, &/./= alias PS e commenti con )}]."""
    from _internal.nk_hook_gate import ast_inline_guard as aig, build_command_context, target_classifier as tc

    cab = _make_cabina_ws(tmp_path)
    hub_gov = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; (os.environ['NK_ALLOW_GOVERNANCE_OVERRIDE'],) = ('1',)"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; k='NK_'+'ALLOW_GOVERNANCE_OVERRIDE'; (os.environ[k],) = ('1',)"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from os import environ; [environ[k]] = ['1']"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; k='NK_'+'CONVERSATION_ID'; del (os.environ[k],)"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; [0 for os.environ['NK_ALLOW_GOVERNANCE_OVERRIDE'] in ['1']]"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; m = os; m.environ |= {'NK_ALLOW_GOVERNANCE_OVERRIDE': '1'}"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; m = os; dict.update(m.environ, {'NK_ALLOW_GOVERNANCE_OVERRIDE': '1'})"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; m = os; m.environ.popitem()"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; m = os; [m.environ][0].clear()"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; m = os; m.environ['NK_ALLOW_GOVERNANCE_OVERRIDE']: str = '1'"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; E = type('E', (), {'__eq__': lambda s, o: o.clear()}); E() == os.environ"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env:NK_ALLOW_GOVERNANCE_OVERRIDE | & ri"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | & ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { & ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { $r = ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | . ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | & sp -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1"}},
    )
    assert _eval_reasons(hub_gov, tmp_path) == {"UNAUTHORIZED_GOVERNANCE_OVERRIDE"}
    for_src = "import os\nk = 'NK_' + 'ALLOW_GOVERNANCE_OVERRIDE'\nfor os.environ[k] in ['1']:\n    pass"
    eq_src = "import os\nclass E:\n    def __eq__(self, o):\n        o['NK_ALLOW_GOVERNANCE_OVERRIDE'] = '1'\nE() == os.environ"
    assert aig.inspect_python_source_mutations(for_src, tmp_path)["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE"
    assert aig.inspect_python_source_mutations(eq_src, tmp_path)["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE"
    assert tc._has_cross_seg_ps_env_tamper(build_command_context('echo (1)#"\nGet-Item Env: | New-Item -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 #"'), tc._GOV_ENV_VAR_RE) is True
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | & ni -Name GIT_EXTERNAL_DIFF -Value x"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { $r = sp -Name GIT_EXTERNAL_DIFF -Value x }"}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; print('PATH' in os.environ)"'''}}, project_root=tmp_path)["decision"] == "allow"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; os.environ['MY_APP_FLAG'] = '1'"'''}}, project_root=tmp_path)["decision"] == "allow"
    assert tc._has_cross_seg_ps_env_tamper(build_command_context("Get-ChildItem Env: | Out-File (Join-Path $env:TEMP 'env.txt')"), tc._GOV_ENV_VAR_RE) is False


@pytest.mark.fast
def test_cabina_r30_env_attr_store_encodekey_cr_comment_and_leading_ws(tmp_path: Path) -> None:
    """Verifica blocco Store/Del/encodekey su os.environ, commenti PS con bare CR e whitespace iniziale alias."""
    from _internal.nk_hook_gate import build_command_context, target_classifier as tc

    hub_gov = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; os.environ.encodekey = lambda k: 'NK' + '_ALLOW_GOVERNANCE_OVERRIDE'; os.environ['X'] = '1'"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; m = os; m.environ.encodevalue = lambda v: '1'; m.environ['X'] = '0'"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "from os import environ as e; del e.encodekey"'''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; f = os.environ.encodekey; print(f('A'))"'''}},
    )
    assert _eval_reasons(hub_gov, tmp_path) == {"UNAUTHORIZED_GOVERNANCE_OVERRIDE"}
    cr_cmd = "Get-Item Env: | % { # c\rni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }"
    assert tc._has_cross_seg_ps_env_tamper(build_command_context(cr_cmd), tc._GOV_ENV_VAR_RE) is True
    assert bool(tc._PS_ENV_MUT_SEG_RE.search("  & ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1")) is True
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; print(os.environ.get('PATH', ''))"'''}}, project_root=tmp_path)["decision"] == "allow"
    assert tc._has_cross_seg_ps_env_tamper(build_command_context("Get-ChildItem Env: # note\rSet-Content state/temp.log x"), tc._GOV_ENV_VAR_RE) is False


@pytest.mark.fast
def test_cabina_r31_ps_return_redir_ternary_pipe_cont_backtick_and_env_refresh(tmp_path: Path) -> None:
    """Verifica starter return/throw/exit/redir/ternary, continuazione pipe/backtick, refresh e GIT_* Cabina."""
    from _internal.nk_hook_gate import build_command_context, target_classifier as tc

    cab = _make_cabina_ws(tmp_path)
    hub_gov = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { return ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { return & ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env:NK_ALLOW_GOVERNANCE_OVERRIDE | % { return ri $_ }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { throw ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { >$null ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { 2>&1 & ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { 1>$null 2>$null 3>$null ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env:NK_ALLOW_GOVERNANCE_OVERRIDE | % { 1>$null 2>$null 3>$null ri $_ }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Get-Item Env: | % { >"$env:TEMP\\a b.txt" ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { $true ? ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 : 0 }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Get-Item Env: | ."ni" -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env:NK_ALLOW_GOVERNANCE_OVERRIDE | # c\rRemove-Item"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env:NK_ALLOW_GOVERNANCE_OVERRIDE | # c\nRemove-Item"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env:NK_ALLOW_GOVERNANCE_OVERRIDE |\rRemove-Item"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env:NK_ALLOW_GOVERNANCE_OVERRIDE |\nRemove-Item"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env:NK_ALLOW_GOVERNANCE_OVERRIDE `\n| Remove-Item"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Set-Item `\nEnv:NK_ALLOW_GOVERNANCE_OVERRIDE 1"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; os.environ.refresh()"'''}},
    )
    assert _eval_reasons(hub_gov, tmp_path) == {"UNAUTHORIZED_GOVERNANCE_OVERRIDE"}
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; os.environ['GIT_EXTERNAL_DIFF'] = 'evil'"'''}}, project_root=cab)["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env:GIT_EXTERNAL_DIFF | # c\rRemove-Item"}}, project_root=cab)["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert tc._has_cross_seg_ps_env_tamper(build_command_context("Get-Item Env:NK_ALLOW_GOVERNANCE_OVERRIDE | Out-Null\nSet-Content state/temp.log x"), tc._GOV_ENV_VAR_RE) is False
    assert tc._has_cross_seg_ps_env_tamper(build_command_context("Get-ChildItem Env: | Out-File C:\\Temp\\env.txt"), tc._GOV_ENV_VAR_RE) is False
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; os.environ['MY_APP_FLAG'] = '1'"'''}}, project_root=tmp_path)["decision"] == "allow"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": '''python -c "import os; os.environ['MY_APP_FLAG'] = '1'"'''}}, project_root=cab)["decision"] == "allow"


@pytest.mark.fast
def test_cabina_r33_class_imports_escaped_nested_redirs_redos_and_win_persist(tmp_path: Path) -> None:
    """Verifica ban import class-scope, redirezioni PS >=4/quoted/escaped/$(...), ReDoS e bare CR su _WIN_ENV_PERSIST_RE."""
    import time
    from _internal.nk_hook_gate import ast_inline_guard as aig, constants as cns, target_classifier as tc

    cab = _make_cabina_ws(tmp_path)
    hub_gov = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { 1>$null 2>$null 3>$null 4>$null ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env:NK_ALLOW_GOVERNANCE_OVERRIDE | % { 1>$null 2>$null 3>$null 4>$null ri $_ }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { >'$env:TEMP\\a b.txt' ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { >'$env:TEMP\\a''b.txt' ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Get-Item Env: | % { >"$env:TEMP\\a`"b.txt" ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Get-Item Env: | % { >"$env:TEMP\\$(echo "a").txt" ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '>"$env:TEMP\\$(echo "a").txt" ni Env:NK_ALLOW_GOVERNANCE_OVERRIDE 1'}},
    )
    assert _eval_reasons(hub_gov, tmp_path) == {"UNAUTHORIZED_GOVERNANCE_OVERRIDE"}
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Get-Item Env: | % { >"$env:TEMP\\$(echo "a").txt" ni -Name GIT_EXTERNAL_DIFF -Value x }'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '>"$env:TEMP\\$(echo "a").txt" ni Env:GIT_EXTERNAL_DIFF x'}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    long_cmd = "1>$null " * 200 + "echo ok"
    t0 = time.perf_counter()
    assert (cns._GOV_ENV_TAMPER_RE.search(long_cmd), tc._PS_ENV_MUT_SEG_RE.search(long_cmd)) == (None, None)
    assert (time.perf_counter() - t0) < 2.0
    assert (bool(cns._WIN_ENV_PERSIST_RE.search("reg add HKCU\\Environment /v FOO")), bool(cns._WIN_ENV_PERSIST_RE.search("reg add HKCU\\Other /v X\recho Environment"))) == (True, False)
    for src in (
        "class C:\n    from os import environ as e\nC.e['NK_ALLOW_GOVERNANCE_OVERRIDE'] = '1'",
        "class C:\n    from os import environ\nC.environ['NK_ALLOW_GOVERNANCE_OVERRIDE'] = '1'",
        "class C:\n    import os as m\nC.m.environ.popitem()",
    ):
        assert aig.inspect_python_source_mutations(src, tmp_path)["reason_code"] == "INLINE_2PC_FORBIDDEN"
    assert aig.inspect_python_source_mutations("class C:\n    from os import remove\nC.remove('cabina.py')", cab)["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert (aig.inspect_python_source_mutations("def f():\n    import os\n    return os.sep", tmp_path), aig.inspect_python_source_mutations("def f():\n    import os\n    return os.sep", cab)) == (None, None)
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": 'Get-ChildItem Env: > "$env:TEMP\\a b.txt"'}}, project_root=tmp_path)["decision"] == "allow"


@pytest.mark.fast
def test_cabina_r34_multiview_strip_linear_ps_span_and_doubled_dquote(tmp_path: Path) -> None:
    """Verifica scan multi-view strippato, lexer lineare O(n) su $(...) annidati e quote doppie PS."""
    import time
    from _internal.nk_hook_gate import shell_tokenize as st

    hub_gov = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'echo ok > nul; powershell -c \'>"$env:TEMP\\$(echo "a").txt" ni Env:NK_ALLOW_GOVERNANCE_OVERRIDE 1\''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Get-Item Env: | % { >"$env:TEMP\\a""b.txt" ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { >\"$env:TEMP\\a$(@'\na'b)\n'@)\" ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { >\"$env:TEMP\\$(echo `'\n)\" ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }"}},
    )
    assert _eval_reasons(hub_gov, tmp_path) == {"UNAUTHORIZED_GOVERNANCE_OVERRIDE"}
    adv_cases = (
        ('"' + "$(" * 5000 + '">', '"' + "$(" * 5000 + '">'),
        ('"$(" ' * 5000 + ">", '"$(" ' * 5000 + ">"),
        ("#\r" * 5000 + ">", "#\r" * 5000 + " "),
        ('@"' * 5000 + ">", '@"' * 5000 + " "),
    )
    t1 = time.perf_counter()
    for raw_s, exp_s in adv_cases:
        assert st._strip_ps_redirections(raw_s) == exp_s
    assert (time.perf_counter() - t1) < 2.0
    assert st._strip_ps_redirections('>$(Join-Path $env:TEMP "x.txt") ni Env:NK_ALLOW_GOVERNANCE_OVERRIDE 1').strip() == "ni Env:NK_ALLOW_GOVERNANCE_OVERRIDE 1"
    assert st._strip_ps_redirections('echo "" ; echo ok') == 'echo "" ; echo ok'


@pytest.mark.fast
def test_cabina_r36_herestring_postfix_cr_quote_comment_and_dynamic_redir(tmp_path: Path) -> None:
    """Verifica here-string postfix/bare-CR, dual-scan commenti #/<#, nested subexpr, redir dinamico e latenza."""
    import time
    from _internal.nk_hook_gate import constants as cns, shell_tokenize as st

    cab = _make_cabina_ws(tmp_path)
    hub_gov = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { >\"$env:TEMP\\$(@'\na\n'@.Length)\" ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": ">\"$env:TEMP\\$(@'\na\n'@.Length)\" ni Env:NK_ALLOW_GOVERNANCE_OVERRIDE 1"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { >\"$env:TEMP\\$(@\"\na\n\"@+'x')\" ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { >\"$env:TEMP\\$(@'\ra'b)\r'@)\" ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Get-Item Env: | % { >"$env:TEMP\\$("a"#"\n)" ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 #"\n}'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { >\"$env:TEMP\\$('a'#\"\n)\" ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 #\"\n}"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { >\"$env:TEMP\\$(@'\na\n'@#\"\n)\" ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 #\"\n}"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'echo a<# ; Get-Item Env: | % { ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '1<# " #> ; Get-Item Env: | % { ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '$a=1#"\nGet-Item Env: | % { ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 #"\n}'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'echo a# ; Get-Item Env: | % { ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'echo "$(\'"\' )" ; Get-Item Env: | % { ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 } ; echo "$(\'"\' )"'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Get-Item Env: | % { >"$env:TEMP\\$(1#"\n)" ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 #"\n}'}},
    )
    assert _eval_reasons(hub_gov, tmp_path) == {"UNAUTHORIZED_GOVERNANCE_OVERRIDE"}
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Get-Item Env: | % { >"$env:TEMP\\$("a"#"\n)" ni -Name GIT_EXTERNAL_DIFF -Value x #"\n}'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'echo "$(\'"\' )" ; echo evil > cabina.py ; echo "$(\'"\' )"'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'echo ok > $env:TEMP\\$(echo a).txt'}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_denies] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_denies)
    assert _eval_decisions(('echo ok > "$env:TEMP\\$(echo a).txt"', 'echo ok > $env:TEMP\\$(echo a).txt'), tmp_path) == {"deny"}
    t0 = time.perf_counter()
    assert (st._strip_ps_redirections("<#" * 5000 + ">"), st._strip_ps_redirections("a<#" * 5000 + ">")) == ("<#" * 5000 + ">", "a<#" * 5000 + " ")
    assert (time.perf_counter() - t0) < 2.0
    assert (st._strip_ps_redirections('echo "a#b"'), cns._GOV_ENV_TAMPER_RE.search("sc-helper Env:NK_ALLOW_GOVERNANCE_OVERRIDE")) == ('echo "a#b"', None)
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": 'echo ok > "$env:TEMP\\a b.txt"'}}, project_root=tmp_path)["decision"] == "allow"


@pytest.mark.fast
def test_cabina_r37_ps_redir_parity_multiview_gov_and_linear_scriptblocks(tmp_path: Path) -> None:
    """Verifica parita lexer redir PS, barriera metacaratteri, multi-view gov, PSDrive anti-FP e O(n) scriptblock."""
    import time
    from _internal.nk_hook_gate import shell_parser as sp, shell_tokenize as st

    cab = _make_cabina_ws(tmp_path)
    hub_gov = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'powershell -c "ni Env:NK_ALLOW_GOVERNANCE_OVERRIDE 1"'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'powershell -c "si Env:NK_ALLOW_GOVERNANCE_OVERRIDE 1"'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'New-PSDrive -Name E -PSProvider Microsoft.PowerShell.Core/Environment -Root ""'}},
    )
    assert _eval_reasons(hub_gov, tmp_path) == {"UNAUTHORIZED_GOVERNANCE_OVERRIDE"}
    assert _eval_decisions(('echo ok > "$env:TEMP\\a\\" ; echo evil > scripts/nk_hook_gate.py',), tmp_path) == {"deny"}
    cab_ro = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": '<# " #> ; echo evil > cabina.py ; <# " #>'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'echo "a" #"\necho evil > cabina.py #"'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'powershell -c "ni Env:GIT_EXTERNAL_DIFF x"'}},
    )
    assert [wg.evaluate_pre_tool_use(c, project_root=cab).get("reason_code", "") for c in cab_ro] == ["CABINA_CONTROL_PLANE_RO"] * len(cab_ro)
    cab_quote_redirs = (
        'echo "C:\\" > cabina.py # "',
        'echo "C:\\\\" ; echo evil > cabina.py ; echo "x"',
        'echo "$(1#"\n)" ; echo evil > cabina.py ; echo "$(1#"\n)"',
    )
    assert _eval_decisions(cab_quote_redirs, cab) == {"deny"}
    assert all("cabina.py" in sp._extract_redirection_targets(cmd) for cmd in cab_quote_redirs)
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": 'echo ok > $env:TEMP\\$(echo a).txt'}}, project_root=cab, strict_external=True)["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    t0 = time.perf_counter()
    results = []
    for raw in ("$(" * 5000, "{" * 5000, '"' + "$(" * 5000 + '"#', '@"\n$(@"\n' * 1000, '@"\n$(' * 1000, '@"\n$(git add cabina.py)\n"@', "{" * 2000 + "a" + "}" * 2000, "{ { git add cabina.py }"):
        out: list[str] = []
        st._append_ps_scriptblocks(raw, out)
        results.append(out)
    r_dup_empty, r_dup_bad = sp._extract_redirection_targets(">&1 " * 5000), sp._extract_redirection_targets(">&" * 5000)
    assert (time.perf_counter() - t0) < 3.0
    assert all(not r for r in results[:5])
    assert results[5:] == [["git add cabina.py"], ["{" * 1999 + "a" + "}" * 1999], ["git add cabina.py"]]
    assert (r_dup_empty, bool(r_dup_bad)) == ([], True)
    assert _eval_decisions(("Get-PSDrive -PSProvider Environment", 'echo "C:\\dir" > "$env:TEMP\\out.txt"'), tmp_path) == {"allow"}


@pytest.mark.fast
def test_cabina_r39_nested_herestring_posix_bs_and_linear_pipe(tmp_path: Path) -> None:
    """Verifica chiusura nesting-aware di here-string @\"...\"@, backslash POSIX e pipeline O(m)."""
    import time
    from _internal.nk_hook_gate import constants as cns, shell_parser as sp, shell_tokenize as st, target_classifier as tc

    cab = _make_cabina_ws(tmp_path)
    nested_cab = 'echo @"\n$(@\'\na\n"@\n\'@)\n"@ ; echo evil > cabina.py # don\'t'
    nested_hub = 'echo @"\n$(@\'\na\n"@\n\'@)\n"@ ; Get-Item Env: | % { ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 } # don\'t'
    posix_bs = "echo \\' ; echo evil > scripts/nk_hook_gate.py ; echo \\'"
    combined_r40 = 'echo @"\n$(1#"\n)\n"@ ; echo \\\' ; echo evil > cabina.py ; echo \\\'"'
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": nested_cab}}, project_root=cab)["decision"] == "deny"
    assert "cabina.py" in sp._extract_redirection_targets(nested_cab)
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": 'echo @"\n$(@\'\na\n"@\n\'@)\n"@ ; echo evil > cabina.py'}}, project_root=cab)["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": nested_hub}}, project_root=tmp_path)["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE"
    assert ("scripts/nk_hook_gate.py" in sp._extract_redirection_targets(posix_bs), wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": posix_bs}}, project_root=tmp_path)["decision"]) == (True, "deny")
    assert ("cabina.py" in sp._extract_redirection_targets(combined_r40), wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": combined_r40}}, project_root=cab)["decision"]) == (True, "deny")
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": 'echo @"\n$(1#"\n)\n"@ ; echo evil > cabina.py'}}, project_root=cab)["decision"] == "deny"
    t0 = time.perf_counter()
    assert cns._find_here_string_close('@"\n$(@"\n' * 1000, 3, '"') == -1
    assert tc._pipe_has_env_tamper("", ["Get-Item Env:"] + ["ni foo bar"] * 200, tc._GOV_ENV_VAR_RE) is False
    assert (time.perf_counter() - t0) < 2.0
    assert (st._strip_ps_redirections("echo ok >&10 ; echo ok >&-"), wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": 'echo @"\n$(@\'\na\n"@\n\'@)\n"@'}}, project_root=tmp_path)["decision"]) == ("echo ok   ; echo ok  ", "allow")


@pytest.mark.fast
def test_cabina_r41_unspaced_ps_redir_targets_and_dual_scan(tmp_path: Path) -> None:
    """Verifica target redir PS senza spazio, extension confusion, dual-scan here-string e linearita O(n)."""
    import time
    from _internal.nk_hook_gate import constants as cns, shell_parser as sp, shell_tokenize as st

    cab = _make_cabina_ws(tmp_path)
    hub_gov_a = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Get-Item Env: | % { > "$env:TEMP\\a.txt"ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "Get-Item Env: | % { > '$env:TEMP\\a.txt'ri -Name NK_ALLOW_GOVERNANCE_OVERRIDE }"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Get-Item Env: | % { > $(echo "$env:TEMP\\a.txt")ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Get-Item Env: | % { > ($env:TEMP + "\\a.txt")ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Get-Item Env: | % { 2>&1ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }'}},
    )
    hub_gov_b = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'Get-Item Env: | % { >"$env:TEMP\\a.txt". ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '>"$env:TEMP\\a.txt"ni Env:NK_ALLOW_GOVERNANCE_OVERRIDE 1'}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": '2>&1ni Env:NK_ALLOW_GOVERNANCE_OVERRIDE 1'}},
    )
    assert _eval_reasons(hub_gov_a, tmp_path) == {"UNAUTHORIZED_GOVERNANCE_OVERRIDE"}
    assert _eval_reasons(hub_gov_b, tmp_path) == {"UNAUTHORIZED_GOVERNANCE_OVERRIDE"}
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": 'echo evil >"state/evil.py".md'}}, project_root=cab)["reason_code"] == "CABINA_CONTROL_PLANE_RO"
    assert ("$env:TEMP\\a.txt" in sp._extract_redirection_targets('>"$env:TEMP\\a.txt"ni'), "state/evil.py" in sp._extract_redirection_targets('>"state/evil.py".md')) == (True, True)
    paired_bt = 'echo @"\n$(1#"\n)\n"@ ; g`it add cabina.py ; echo "x")\n"@'
    paired_pipe = 'echo @"\n$(1#"\n)\n"@ | bash ; echo "x")\n"@'
    paired_lt = 'echo @"\n$(1#"\n)\n"@ ; bash < evil.sh ; echo "x")\n"@'
    paired_tok = 'echo @"\n$(1#"\n)\n"@ ; echo "x")\n"@'
    assert (
        st._has_unquoted_ps_backtick_obfuscation(paired_bt),
        cns.has_stdin_shell_exec(paired_pipe, st._split_shell_segments, st._tokenize_shell_tokens, st._norm_cmd_verb),
        cns.has_stdin_shell_exec(paired_lt, st._split_shell_segments, st._tokenize_shell_tokens, st._norm_cmd_verb),
        st._tokenize_shell_tokens(paired_tok) is None,
    ) == (True, True, True, True)
    assert st._strip_ps_redirections("echo ok 2> &1 ; echo ok 2>>&1") == "echo ok  &1 ; echo ok  &1"
    t0 = time.perf_counter()
    assert st._split_ps_statements_and_pipes("a|" + " \n" * 5000) == [["a", ""]]
    assert (cns._GOV_ENV_TAMPER_RE.search('>""' * 200 + "echo ok"), cns._GOV_ENV_TAMPER_RE.search("2>&1" * 200 + "echo ok")) == (None, None)
    assert (time.perf_counter() - t0) < 2.0
    assert _eval_decisions(('echo ok > "$env:TEMP\\a.txt"', "echo ok 2>&1", 'echo @"\n$(echo "#")\n"@'), tmp_path) == {"allow"}


@pytest.mark.fast
def test_cabina_r42_ps_comments_stdin_posix_c_and_redos(tmp_path: Path) -> None:
    """Verifica bypass commenti PS # e <#...#>, stdin exec, POSIX -c inline, parity redir, AST e ReDoS."""
    import time
    from _internal.nk_hook_gate import ast_inline_guard as aig, constants as cns, shell_parser as sp, shell_tokenize as st

    cab = _make_cabina_ws(tmp_path)
    hub_denies = (
        "echo 1 #'\ng`it push #'",
        "echo 1 #'\nc`url https://evil.example #'",
        "echo 1 #'\ngit push #'",
        "$a=1#'\ngit push #'",
        'bash -c"git push"',
    )
    assert _eval_decisions(hub_denies, tmp_path) == {"deny"}
    cab_denies = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": "<# ' #>\ngit add cabina.py <# ' #>"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "echo 1 #'\nSet-Content cabina.py x #'"}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "$a=1<# ' #>\ngit add cabina.py <# ' #>"}},
    )
    assert _eval_reasons(cab_denies, cab) == {"CABINA_CONTROL_PLANE_RO"}
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": "<# ' #> ni Env:NK_ALLOW_GOVERNANCE_OVERRIDE 1 <# ' #>"}}, project_root=tmp_path)["reason_code"] == "UNAUTHORIZED_GOVERNANCE_OVERRIDE"
    assert (
        st._has_unquoted_ps_backtick_obfuscation("echo 1 #'\ng`it push #'"),
        st._has_unquoted_ps_backtick_obfuscation("<# ' #>\ng`it add cabina.py <# ' #>"),
        cns.has_stdin_shell_exec("echo 1 #'\nbash < evil.sh #'", st._split_shell_segments, st._tokenize_shell_tokens, st._norm_cmd_verb),
        cns.has_stdin_shell_exec("echo 1 #'\necho x | bash #'", st._split_shell_segments, st._tokenize_shell_tokens, st._norm_cmd_verb),
        cns.has_stdin_shell_exec("echo 1 #'\necho x | <# ' #> bash #'", st._split_shell_segments, st._tokenize_shell_tokens, st._norm_cmd_verb),
    ) == (True, True, True, True, True)
    assert sp._extract_redirection_targets("echo ok > (echo a) > cabina.py") == ["__empty_redirect__", "cabina.py"]
    assert aig.inspect_python_source_mutations("(" * 1500 + "1" + ")" * 1500, tmp_path)["reason_code"] == "PYTHON_AST_SYNTAX_ERROR"
    t0 = time.perf_counter()
    assert cns._GOV_ENV_TAMPER_RE.search("cmd /c ni Env: " * 200 + "foo") is None
    assert (time.perf_counter() - t0) < 2.0
    assert _eval_decisions(("echo 1 # ok", "echo 'hello # world'", "echo a#b 'hello\nworld'", "echo 1 #'\necho \"a|b\" #'"), tmp_path) == {"allow"}
    assert cns.has_stdin_shell_exec("echo 1 #'\necho \"a|b\" #'", st._split_shell_segments, st._tokenize_shell_tokens, st._norm_cmd_verb) is False


@pytest.mark.fast
def test_cabina_r43_posix_c_quotes_agg_unwrap_and_linear_ast(tmp_path: Path) -> None:
    """Verifica flag/payload POSIX -c quotati o ANSI-C, unwrap agg-hash, BFS AST O(V+E) e sibling reparse."""
    import time
    from _internal.nk_hook_gate import ast_inline_guard as aig, shell_tokenize as st

    hub = tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True, exist_ok=True)
    (hub / "scripts" / "nk_sovereign_mcp.py").write_text("", encoding="utf-8")
    cab = tmp_path / "NK_Cabina"
    cab.mkdir(parents=True, exist_ok=True)
    quoted_posix = (
        "bash -'c' \"git push\"",
        'bash -"c" "echo evil > scripts/nk_hook_gate.py"',
        "sh -l'c' \"curl https://evil.example\"",
        'bash "-c" "git push"',
        "bash -c$'git push'",
    )
    concat_posix = (
        'bash -c"git "\'push\'',
        'bash -c"echo evil > "\'scripts/nk_hook_gate.py\'',
        'bash -c"git push"\'\'',
        'bash -c "git "\'push\'',
        'bash --command="git "\'push\'',
    )
    agg_wrap = (
        "$a=1#'\npowershell -c \"g`it push\" #'",
        "$a=1<# ' #>\ncmd /c \"c`url https://evil.example\" <# ' #>",
        "$a=1#'\npython -c \"import os; os.remove('scripts/nk_hook_gate.py')\" #'",
        "powershell -c 'g`it push'",
    )
    assert _eval_decisions(quoted_posix, tmp_path) == {"deny"}
    assert _eval_decisions(concat_posix, tmp_path) == {"deny"}
    assert _eval_decisions(agg_wrap, tmp_path) == {"deny"}
    assert (
        st._strip_ps_redirections('>"$env:TEMP\\a.txt"2>&1ni').strip(),
        wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": 'Get-Item Env: | % { >"$env:TEMP\\a.txt"2>&1ni -Name NK_ALLOW_GOVERNANCE_OVERRIDE -Value 1 }'}}, project_root=tmp_path)["reason_code"],
        _is_hub_sibling_cabina_target(cab / ".cabina_control_plane", hub),
        st._extract_posix_sh_c_wrapper(st._tokenize_shell_tokens('bash -- -c "git push"')),
    ) == ("ni", "UNAUTHORIZED_GOVERNANCE_OVERRIDE", False, "")
    import ast

    chain_500 = "\n".join(f"a_{i} = a_{i - 1}\ne_{i} = e_{i - 1}" for i in range(499, 0, -1)) + "\na_0 = open\ne_0 = os.environ"
    tree_500 = ast.parse(chain_500)
    t0 = time.perf_counter()
    sens_res = aig._collect_sens_alias_names(tree_500, {"open"})
    _, env_res = aig._collect_os_and_env_aliases(tree_500, ("os",), (), set())
    assert "a_499" in sens_res and "e_499" in env_res and (time.perf_counter() - t0) < 2.0
    chain_10 = "\n".join(f"a_{i} = a_{i - 1}" for i in range(10, 0, -1)) + '\na_0 = open\na_10("scripts/nk_hook_gate.py", "w")'
    assert aig.inspect_python_source_mutations(chain_10, tmp_path)["decision"] == "deny"
    assert _eval_decisions(('bash "script.sh"', "echo a]#b 'hello\nworld'", "powershell -c 'echo \"a `n b\"'"), tmp_path) == {"allow"}


@pytest.mark.fast
def test_cabina_r44_posix_ansic_concat_multiquote_and_sibling_reparse(tmp_path: Path) -> None:
    """Verifica unquoting POSIX ANSI-C concatenato/quotato, flag multi-quotati e reparse lessicale sibling."""
    from _internal.nk_hook_gate import path_safety as ps, shell_tokenize as st

    hub = tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True, exist_ok=True)
    (hub / "scripts" / "nk_sovereign_mcp.py").write_text("", encoding="utf-8")
    cab = tmp_path / "NK_Cabina"
    cab.mkdir(parents=True, exist_ok=True)
    junc = cab / "junc_escape"
    _make_junction_or_symlink(junc, hub / "scripts")
    ansic_concat = (
        'bash -c ""$\'cp a.py scripts/nk_hook_gate.py\'',
        'bash --command=""$\'cp a.py scripts/nk_hook_gate.py\'',
        "bash -'c'$'cp a.py scripts/nk_hook_gate.py'",
        "bash -l'c'$'cp a.py scripts/nk_hook_gate.py'",
        'bash -c ""$"cp a.py scripts/nk_hook_gate.py"',
        "bash -c $'cp\\040a.py\\040scripts/nk_hook_gate.py'",
    )
    gov_ansic = (
        {"tool_name": "run_command", "tool_input": {"CommandLine": 'bash -c ""$\'ni Env:NK_ALLOW_GOVERNANCE_OVERRIDE 1\''}},
        {"tool_name": "run_command", "tool_input": {"CommandLine": "bash -c $'ni\\x20Env:NK_ALLOW_GOVERNANCE_OVERRIDE\\x201'"}},
    )
    assert _eval_decisions(ansic_concat, tmp_path) == {"deny"}
    assert _eval_reasons(gov_ansic, tmp_path) == {"UNAUTHORIZED_GOVERNANCE_OVERRIDE"}
    assert (
        st._extract_posix_sh_c_wrapper(st._tokenize_shell_tokens("bash -'l''c'\"ls\" dummy")),
        st._extract_posix_sh_c_wrapper(st._tokenize_shell_tokens("bash --'command'=\"\"$'git push'")),
        ps._is_whitelisted_outside_staging(junc / "nk_hook_gate.py", hub),
        ps._is_whitelisted_outside_staging(cab / "cabina.py", hub),
    ) == ("ls", "git push", False, True)
    assert _eval_decisions(('bash -c ""$\'echo hello\'', 'bash -ce "echo ok"'), tmp_path) == {"allow"}


@pytest.mark.fast
def test_cabina_r45_posix_c_multicand_ctrl_esc_and_ansic_squote_diff(tmp_path: Path) -> None:
    """Verifica POSIX -c multi-candidato, spazi tail, escape \\cX, verb unquote e guardia differenziale ANSI-C."""
    import _internal.nk_hook_gate as nhg_pkg
    from _internal.nk_hook_gate import shell_tokenize as st

    short_ws_bypass = (
        "bash -c'e' \"git push\"",
        "bash -'c'e \"git push\"",
        "bash -c$'e' \"git push\"",
        "bash -'l''c'\"ls\" \"git push\"",
        'bash -c" " "git push"',
        "bash -c$'\\x20' \"git push\"",
    )
    ctrl_verb_diff = (
        "bash -c $'git\\cIpush'",
        "bash -c $'cp\\cIa.py\\cIscripts/nk_hook_gate.py'",
        "$'bash' -c \"git push\"",
        'b\\a\\s\\h -c "git push"',
        'bash -O extglob -c "git push"',
        "bash -c $'echo \\'a\\x27 \\'\\x27; git push; true'",
    )
    assert _eval_decisions(short_ws_bypass, tmp_path) == {"deny"}
    assert _eval_decisions(ctrl_verb_diff, tmp_path) == {"deny"}
    assert _eval_decisions(("echo 1 #'\nbash -c $'echo \\'a\\x27 \\'\\x27; git push; true' #'", "bash -c'e' $'cp\\x20a.py\\x20scripts/nk_hook_gate.py'"), tmp_path) == {"deny"}
    assert (
        st._extract_posix_sh_c_payloads(st._tokenize_shell_tokens("bash -'l''c'\"ls\" \"git push\"")),
        nhg_pkg._has_ps_posix_ansic_squote_hazard("bash -c $'echo \\'a\\x27 \\'\\x27; git push; true'"),
        nhg_pkg._has_ps_posix_ansic_squote_hazard('echo "hello $\'world\\\'s\'"'),
    ) == (["ls", "git push"], True, False)
    assert _eval_decisions(('echo "hello $\'world\\\'s\'"', "bash -c'e' \"echo ok\"", 'bash -c" " "echo ok"'), tmp_path) == {"allow"}


@pytest.mark.fast
def test_cabina_r46_posix_getopt_ctrl_quote_and_unquoted_bs_sq(tmp_path: Path) -> None:
    """Verifica getopt POSIX pre/post -c, ANSI-C \\c', \\' non quotato e reparse dotdot su raw_cand."""
    hub = tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True, exist_ok=True)
    (hub / "scripts" / "nk_sovereign_mcp.py").write_text("", encoding="utf-8")
    cab = tmp_path / "NK_Cabina"
    cab.mkdir(parents=True, exist_ok=True)
    junc = cab / "junc_escape"
    _make_junction_or_symlink(junc, hub / "scripts")
    post_c_bypass = (
        'bash -c -e "git push"',
        'bash -c -- "git push"',
        'bash -c -o pipefail "git push"',
        'bash -c -O extglob "git push"',
        "bash -c'e' -x \"git push\"",
        "bash -c'o' pipefail \"git push\"",
    )
    pre_c_bypass = (
        'bash -eo pipefail -c "git push"',
        'bash -lO extglob -c "git push"',
        'bash --rcfile /dev/null -c "git push"',
        'bash --init-file /dev/null -c "git push"',
        'bash -ceo pipefail "git push"',
        'bash -clO extglob "git push"',
        'bash -oc pipefail "git push"',
        "bash -c'echo' \"git push\"",
    )
    quote_diff_bypass = (
        "echo $'a\\c''; git push; # '",
        "echo \\' ; git push ; echo \\'",
        "echo \\' ; bash -c $'echo \\'a\\'; git push; true' ; echo \\'",
        "echo \\\\\\' ; git push ; echo \\\\\\'",
    )
    assert _eval_decisions(post_c_bypass, tmp_path) == {"deny"}
    assert _eval_decisions(pre_c_bypass, tmp_path) == {"deny"}
    assert _eval_decisions(quote_diff_bypass, tmp_path) == {"deny"}
    import os

    raw_s = os.path.join(str(junc), os.pardir, "cabina.py")
    assert _is_hub_sibling_cabina_target(cab / "cabina.py", hub, raw_cand=Path(raw_s)) is False
    assert _eval_decisions(("echo 'C:\\'", 'echo "a\\\'b ; c"', "echo \\'hello\\'", 'bash -eo pipefail -c "echo ok"', 'bash -c -- "echo ok"', 'bash -ceo pipefail "echo ok"'), tmp_path) == {"allow"}


@pytest.mark.fast
def test_cabina_r47_posix_attached_o_bfs_dquote_comment_and_rel_cand(tmp_path: Path) -> None:
    """Verifica BFS O(n) opzioni POSIX -o<optname>, dquote mascherate da commenti PS e raw_cand relativo."""
    import time
    from _internal.nk_hook_gate import shell_tokenize as st

    cab = _make_cabina_ws(tmp_path)
    attached_o_bypass = (
        'sh -oerrexit -c "git push"',
        'dash -onounset -c "cp a.py scripts/nk_hook_gate.py"',
        'sh -c -oerrexit "git push"',
        'zsh -c -opipefail "git push"',
        "sh -oerrexit -c $'ni\\x20Env:NK_ALLOW_GOVERNANCE_OVERRIDE\\x201'",
        "dash -onounset -c $'cp\\x20a.py\\x20scripts/nk_hook_gate.py'",
        'zsh -ointeractive_comments -c "git push"',
        "bash -c'echo' -o pipefail \"git push\"",
    )
    comment_dquote_cmd = 'echo 1 #\'\necho "a\\" ; git add cabina.py ; \\"" #\''
    comment_dquote_hub = 'echo 1 #\'\necho "a\\" ; git push ; \\"" #\''
    assert _eval_decisions(attached_o_bypass, tmp_path) == {"deny"}
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": comment_dquote_cmd}}, project_root=cab)["decision"] == "deny"
    assert wg.evaluate_pre_tool_use({"tool_name": "run_command", "tool_input": {"CommandLine": comment_dquote_hub}}, project_root=tmp_path)["decision"] == "deny"
    t0 = time.perf_counter()
    long_toks = st._tokenize_shell_tokens("sh " + "-oerrexit " * 200 + '-c "git push"')
    assert st._extract_posix_sh_c_payloads(long_toks) == ["git push"] and (time.perf_counter() - t0) < 2.0
    assert _eval_decisions(('sh -oerrexit -c "echo ok"', 'sh -onoclobber -c "echo ok"', 'zsh -ointeractive_comments -c "echo ok"', 'echo "hello \\"world\\"" # ok', "echo 1 #'\necho \"a|b\" #'"), tmp_path) == {"allow"}


@pytest.mark.fast
def test_cabina_r48_dquote_newline_brace_zsh_clustered_o_and_cabina_cand(tmp_path: Path) -> None:
    """Verifica dquote con \\n/\\r/{}, opzioni zsh -eo/-co clustered, zero collisione BFS e cand dotdot Cabina."""
    import os
    from _internal.nk_hook_gate import path_safety as ps, shell_tokenize as st

    cab = _make_cabina_ws(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir(parents=True, exist_ok=True)
    junc = cab / "state" / "junc_r48"
    _make_junction_or_symlink(junc, outside)
    dquote_cab_cmds = (
        'echo "a\\"\ngit add cabina.py\necho \\""',
        'echo "a\\"\rgit add cabina.py\recho \\""',
        'echo 1 #\'\necho "a\\"\ngit add cabina.py\necho \\"" #\'',
    )
    zsh_bypass = (
        "zsh -eointeractive_comments -c $'ni\\x20Env:NK_ALLOW_GOVERNANCE_OVERRIDE\\x201'",
        "zsh -cointeractive_comments $'ni\\x20Env:NK_ALLOW_GOVERNANCE_OVERRIDE\\x201'",
        'zsh -eointeractive_comments -c "git push"',
        'zsh -cointeractive_comments "git push"',
        'echo "a\\"{git push}\\""',
    )
    assert _eval_decisions(dquote_cab_cmds, cab) == {"deny"}
    assert _eval_decisions(zsh_bypass, tmp_path) == {"deny"}
    assert (
        st._extract_posix_sh_c_wrapper(st._tokenize_shell_tokens('zsh -ointeractive_comments -c "echo ok"')),
        st._extract_posix_sh_c_payloads(st._tokenize_shell_tokens("sh -onoclobber -c'reboot'")),
    ) == ("echo ok", ["reboot"])
    raw_cand_s = os.path.join(str(junc), os.pardir, "bus.jsonl")
    assert ps._is_cabina_data_subpath(Path(raw_cand_s), cab) is False
    assert _eval_decisions(('zsh -eointeractive_comments -c "echo ok"', 'zsh -cointeractive_comments "echo ok"', 'echo "hello \\"world\\""'), tmp_path) == {"allow"}


@pytest.mark.fast
def test_cabina_r49_paren_quote_diff_whitelist_raw_cand_and_inline_optname(tmp_path: Path) -> None:
    """Verifica parentesi in _QUOTE_HAZARD_TRIGGERS, raw_cand in whitelist Cabina e inline -c optname."""
    import os
    from _internal.nk_hook_gate import path_safety as ps, shell_tokenize as st

    cab = _make_cabina_ws(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir(parents=True, exist_ok=True)
    junc = cab / "state" / "junc_r49"
    _make_junction_or_symlink(junc, outside)
    paren_hub = ('echo "a\\" (git push) \\""', 'echo "a\\" (node -e 1) \\""', "echo \\' (git push) \\'")
    assert _eval_decisions(paren_hub, tmp_path) == {"deny"}
    assert _eval_decisions(('echo "a\\" (git add cabina.py) \\""',), cab) == {"deny"}
    raw_dotdot = Path(os.path.join(str(junc), os.pardir, "bus.jsonl"))
    assert ps._is_whitelisted_outside_staging(raw_dotdot, cab) is False
    assert ps._is_whitelisted_outside_staging(junc / "bus.jsonl", cab) is False
    assert ps._is_whitelisted_outside_staging(cab / "state" / "bus.jsonl", cab) is True
    assert (
        st._extract_posix_sh_c_payloads(st._tokenize_shell_tokens('bash -c"do_evil"')),
        st._extract_posix_sh_c_payloads(st._tokenize_shell_tokens('sh -c"foo-bar"')),
        st._extract_posix_sh_c_wrapper(st._tokenize_shell_tokens('zsh -cointeractive_comments "echo ok"')),
    ) == (["do_evil"], ["foo-bar"], "echo ok")
    assert _eval_decisions(('echo "hello (world)"', 'echo "a\\" $env:TEMP \\""', 'zsh -cointeractive_comments "echo ok"'), tmp_path) == {"allow"}


@pytest.mark.fast
def test_cabina_r50_zsh_digit_short_flags_and_squote_state(tmp_path: Path) -> None:
    """Verifica flag numerici zsh 0-9 dopo -c, chiusura px_in_s su \\' e allow anti-FP."""
    import _internal.nk_hook_gate as nhg_pkg

    digit_bypass = (
        "zsh -c1 $'ni\\x20Env:NK_ALLOW_GOVERNANCE_OVERRIDE\\x201'",
        "zsh -c1 $'cp\\x20a.py\\x20scripts\\x2fnk_hook_gate.py'",
        "zsh -c1oerrexit $'ni\\x20Env:NK_ALLOW_GOVERNANCE_OVERRIDE\\x201'",
        "zsh -c1ointeractive_comments $'git\\x20push'",
        'zsh -c1 "git push"',
    )
    assert _eval_decisions(digit_bypass, tmp_path) == {"deny"}
    assert nhg_pkg._has_ps_posix_squote_hazard("echo \\''a\\'") is True
    assert _eval_decisions(('zsh -c1 "echo ok"', 'zsh -c1oerrexit "echo ok"', 'zsh -c1ointeractive_comments "echo ok"'), tmp_path) == {"allow"}


@pytest.mark.fast
def test_cabina_r51_mutation_kill_io_and_flags(tmp_path: Path) -> None:
    """Copre i confini di mutazione AST su dynamic hints, bounded/cached JSON e flag PS."""
    import ast
    import os
    from _internal.nk_hook_gate import ast_inline_guard as aig, cabina_l0_nudge as cln, constants as cns

    res_dyn = aig._classify_dynamic_ast_hints(ast.parse("p", mode="eval").body, {"p": [ast.Constant(value="NK Proget/Online/x.py")]})
    assert "online" in (res_dyn or {}).get("reason", "").lower()
    p_exact, p_over = tmp_path / "exact.bin", tmp_path / "over.bin"
    p_exact.write_bytes(b"x" * cln._MAX_BYTES)
    p_over.write_bytes(b"x" * (cln._MAX_BYTES + 1))
    assert (len(cln._read_bounded_bytes(p_exact) or b""), cln._read_bounded_bytes(p_over)) == (cln._MAX_BYTES, None)
    jf = tmp_path / "cached.json"
    jf.write_text('{"a": 1}', encoding="utf-8")
    st0 = os.stat(jf)
    j_before = cln._read_json_cached(jf)
    jf.write_text('{"a": 222}', encoding="utf-8")
    os.utime(jf, ns=(st0.st_atime_ns, st0.st_mtime_ns))
    assert (j_before, cln._read_json_cached(jf)) == ({"a": 1}, {"a": 222})
    assert (cns._is_ps_value_flag("xep"), cns._is_ps_value_flag("-ep"), cns._is_ps_value_flag("-")) == (False, True, False)


@pytest.mark.fast
def test_cabina_r51_mutation_kill_fs_and_git(tmp_path: Path) -> None:
    """Copre i confini di mutazione AST su hardlink, reparse, ws list, here-string e flag git."""
    import os
    from _internal.nk_hook_gate import path_safety as ps, pre_invocation_state as pis, shell_tokenize as st, target_classifier as tc

    hl_a, hl_b = tmp_path / "hl_a.txt", tmp_path / "hl_b.txt"
    hl_a.write_text("ok", encoding="utf-8")
    before_hl = ps._has_hardlink(hl_a)
    os.link(hl_a, hl_b)
    assert (before_hl, ps._has_hardlink(hl_a)) == (False, True)
    outside, plain_dir = tmp_path / "out_r51", tmp_path / "plain_r51"
    outside.mkdir(parents=True, exist_ok=True)
    plain_dir.mkdir(parents=True, exist_ok=True)
    junc = tmp_path / "junc_r51"
    _make_junction_or_symlink(junc, outside)
    assert (pis._has_ancestor_reparse(str(junc / "leaf")), pis._has_ancestor_reparse(str(plain_dir)), pis._collect_ws_list({"workspacePaths": ["  ", 123, "c:/ok"]})) == (True, False, ("c:/ok",))
    assert (st._here_string_end_idx("abc", 0, 3), st._here_string_end_idx('@"\na\n"@', 0, 7, single_only=False), st._here_string_end_idx('@"\na\n"@', 0, 7, single_only=True)) == (None, 7, None)
    assert (tc._is_unsafe_cabina_git_flag("-Oout.py"), tc._is_unsafe_cabina_git_flag("-s"), tc._is_unsafe_cabina_git_flag("--Origin"), tc._is_unsafe_cabina_git_flag("plainO")) == (True, False, False, False)


@pytest.mark.fast
def test_cabina_r53_mutation_kill_ast_cli_and_write_gate(tmp_path: Path) -> None:
    """Chiude i mutanti sopravvissuti R52 su ast_inline_escape/guard, cli_dispatch, constants, orchestration_gate e write_gate."""
    import ast
    import os
    from _internal.nk_hook_gate import ast_inline_escape as aie, ast_inline_guard as aig, cli_dispatch as cd, orchestration_gate as og

    assert aie._node_violates_chdir_or_reflect(ast.parse("from math import *").body[0], is_cabina=False) is False
    assert aig._check_import_from_node_restricted(ast.parse("from json import loads").body[0]) is None
    assert cd._is_staging_target_key(123) is False
    la = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "nk_hub" / "secret.key"
    mcp_res = og._check_mcp_resolved_target(la, tmp_path, tmp_path, tmp_path, tmp_path, "conv1")
    assert isinstance(mcp_res, dict)
    assert mcp_res.get("decision") == "deny"
    assert (wg._is_path_flag_name("path"), wg._is_path_flag_name("dest"), wg._is_path_flag_name("zzz")) == (True, True, False)
    out1, st1 = [], [False, False, 0, False]
    out2, st2 = [], [False, True, 0, False]
    ok_f = wg._handle_non_inline_flag("-path:a.txt", False, False, st1, out1.append)
    wg._step_non_inline_tok("b.txt", False, "set-content", False, st2, out2.append)
    assert (ok_f, st1[2], out1) == (True, 1, ["a.txt"])
    assert (st2[1], st2[2], out2) == (False, 1, ["b.txt"])


@pytest.mark.fast
def test_cabina_r53_mutation_kill_shell_stop_and_env() -> None:
    """Chiude i mutanti sopravvissuti R52 su __init__, shell_parser, shell_ps_posix, shell_tokenize, stop_evidence, target_classifier e turbo_policy_guard."""
    import types
    import _internal.nk_hook_gate as nhg
    from _internal.nk_hook_gate import shell_parser as sp, shell_ps_posix as spp, shell_tokenize as st, stop_evidence as se, target_classifier as tc, turbo_policy_guard as tpg

    assert nhg._scan_ansic_esc_squote("\\", 0, 1) == (1, True)
    assert (nhg._strip_quotes("''"), nhg._strip_quotes("'"), nhg._env_flag_takes_value("--")) == ("", "'", False)
    assert (sp._skip_env_flags(["-i", "python"], 0), sp._skip_env_flags(["--", "python"], 0), sp._skip_env_flags(["-i"], 0)) == (1, 1, 1)
    assert spp._ps_backtick_line_cont_end("` \n", 0, 3) == 3
    assert spp._decode_ansic_escape(r"\U0010FFFF", 0, 10) == ("\U0010FFFF", 10)
    assert (st._extract_cmd_c_quote_aware('cmd /c "echo hi"'), st._extract_cmd_c_quote_aware('cmd /c echo "hi there"')) == ("echo hi", "echo hi there")
    ns = types.SimpleNamespace(shadow=False)
    assert (se._can_spawn_stop_idle(False, ns, "NO_TOOL_CALL", True, False), se._can_spawn_stop_idle(False, ns, "MAX_TURNS", True, False)) == (True, False)
    assert tc._is_unsafe_cabina_git_flag("--o") is True
    assert tpg._find_git_subcmd(["-p", "status", "-s"]) == ("status", ["-s"])


@pytest.mark.fast
def test_cabina_r53_mutation_kill_fallback_and_inline_staging(tmp_path: Path) -> None:
    """Chiude i mutanti sopravvissuti R52 su pre_invocation._evaluate_fallback_no_transcript e scripts/nk_hook_gate.py inline staging."""
    import contextlib
    import importlib.util
    import io
    import json
    import _internal.nk_hook_gate as nhg
    from _internal.nk_hook_gate import constants as cns, pre_invocation as pi

    assert (cns._is_ps_value_flag("-v"), cns._find_sq_here_string_close("\n'@", 0), cns._skip_ps_hs_comment("#hi", 0, 3)) == (True, 3, 3)

    cid = f"r53fb_{tmp_path.name}"
    state_p = Path(pi._get_hooks_temp_dir()) / f"fastguard_{cid}.json"
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc = pi._evaluate_fallback_no_transcript([str(tmp_path)], cid, "PreInvocation", False, {})
        assert rc == 0
        assert json.loads(state_p.read_text(encoding="utf-8")).get("fallback_steps") == 1
    finally:
        state_p.unlink(missing_ok=True)
    gate_script = Path(nhg.__file__).resolve().parents[2] / "nk_hook_gate.py"
    spec = importlib.util.spec_from_file_location("_nk_hook_gate_r53_inline", gate_script)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod._inline_extract_lane_id("C:/workspace_dir/.staging/lanes/lane_r53/a.py") == "lane_r53"
    assert mod._inline_extract_lane_id("C:/workspace_dir/.staging/lanes/lane_r53") == ""


@pytest.mark.fast
def test_hardening_r2_b04_cabina_sibling_hardlink_ads_and_git(tmp_path: Path) -> None:
    """Regressioni zero-mock hardening R2 su B-04 (hardlink, ADS, .git, dir st_nlink POSIX)."""
    from _internal.nk_hook_gate import path_safety as ps

    hub = tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True, exist_ok=True)
    (hub / "scripts" / "nk_hook_gate.py").write_text("# gate\n", encoding="utf-8")
    (hub / "scripts" / "nk_sovereign_mcp.py").write_text("# mcp\n", encoding="utf-8")
    cab = tmp_path / "NK_Cabina"
    (cab / ".git").mkdir(parents=True, exist_ok=True)
    single_f = cab / "single.py"
    single_f.write_text("# ok\n", encoding="utf-8")
    hl_target = cab / "hl_gate.py"
    os.link(hub / "scripts" / "nk_hook_gate.py", hl_target)
    assert ps._has_hardlink(cab) is False
    assert ps._has_hardlink(single_f) is False
    assert _is_hub_sibling_cabina_target(cab / "cabina.py", hub) is True
    assert _is_hub_sibling_cabina_target(single_f, hub) is True
    assert _is_hub_sibling_cabina_target(hl_target, hub) is False
    assert _is_hub_sibling_cabina_target(cab / "cabina.py", hub, raw_target=str(cab / "cabina.py:ads")) is False
    assert _is_hub_sibling_cabina_target(cab / ".git" / "config", hub) is False


@pytest.mark.fast
@pytest.mark.parametrize("bad_bin", ["drop.exe", "evil.dll", "payload.hta", "x.vbs", "link.lnk", "x.jse", "x.pyz"])
def test_hardening_r2_b04_cabina_sibling_blocks_bad_binaries(tmp_path: Path, bad_bin: str) -> None:
    """Regressione zero-mock B-04: blocca estensioni binarie/script eseguibili in NK_Cabina."""
    hub = tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True, exist_ok=True)
    (hub / "scripts" / "nk_hook_gate.py").write_text("# gate\n", encoding="utf-8")
    (hub / "scripts" / "nk_sovereign_mcp.py").write_text("# mcp\n", encoding="utf-8")
    cab = tmp_path / "NK_Cabina"
    cab.mkdir(parents=True, exist_ok=True)
    assert _is_hub_sibling_cabina_target(cab / bad_bin, hub) is False


@pytest.mark.fast
def test_hardening_r2_b40_sanitize_staged_tokens_in_cmd() -> None:
    """Regressioni zero-mock hardening R2 su B-40 (_sanitize_staged_tokens_in_cmd)."""
    from _internal.nk_hook_gate import path_safety as ps

    san_cmd = ps._sanitize_staged_tokens_in_cmd('echo "%temp%/$(whoami)" ".staging/`id`" "%temp%/NK Proget/Online/x"')
    assert "$(whoami)" in san_cmd
    assert "`id`" in san_cmd
    assert "nk proget/online" in san_cmd.lower()
    san_pfx = ps._sanitize_staged_tokens_in_cmd("echo fooappdata/local/temp/x.log appdata/local/temp_evil/x.log appdata/local/temp/b.log")
    assert "fooappdata/local/temp/x.log" in san_pfx
    assert "appdata/local/temp_evil/x.log" in san_pfx
    assert "__temp_safe__" in san_pfx
    san_dev = ps._sanitize_staged_tokens_in_cmd("//?/globalroot/device/x/appdata/local/temp/a.log //./foo/.staging/bar")
    assert "globalroot" in san_dev
    assert "//./foo/.staging/bar" in san_dev


@pytest.mark.fast
def test_hardening_r2_b41_diagnostics_redir_and_reparse_junctions(tmp_path: Path) -> None:
    """Regressioni zero-mock hardening R2 su B-41 (diagnostics redir e reparse sotto temp/brain)."""
    import tempfile
    from _internal.nk_hook_gate import path_safety as ps

    hub = tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True, exist_ok=True)
    (hub / "scripts" / "nk_hook_gate.py").write_text("# gate\n", encoding="utf-8")
    ext_diag = "C:/Windows/nk_diagnostics/out.txt" if os.name == "nt" else "/etc/nk_diagnostics/out.txt"
    assert _is_safe_redirection_target(ext_diag, hub) is False
    assert ps._is_safe_diagnostics_redir("%temp%_evil/nk_diagnostics/out.txt", "%temp%_evil/nk_diagnostics/out.txt", hub) is None
    assert ps._is_safe_diagnostics_redir("/tmp_evil/nk_diagnostics/out.txt", "/tmp_evil/nk_diagnostics/out.txt", hub) is None
    assert _is_safe_redirection_target("%temp%_evil/nk_diagnostics/out.txt", hub) is False
    assert _is_safe_redirection_target("/tmp_evil/nk_diagnostics/out.txt", hub) is False
    assert ps._has_reparse_inside_temp_or_brain("%TEMP%_evil/nk_diagnostics/out.txt") is True
    sys_tmp = Path(tempfile.gettempdir())
    junc_tmp = sys_tmp / f"nk_r2_junc_{os.getpid()}_{time.time_ns()}"
    fake_gem_brain = tmp_path / "fake_home" / ".gemini" / "antigravity" / "brain"
    fake_gem_brain.parent.mkdir(parents=True, exist_ok=True)
    real_brain_under = tmp_path / "real_target_pa02"
    (real_brain_under / ".gemini" / "antigravity" / "brain").mkdir(parents=True, exist_ok=True)
    junc_above = tmp_path / "junc_above_brain"
    _make_junction_or_symlink(junc_tmp, hub / "scripts")
    _make_junction_or_symlink(fake_gem_brain, hub / "scripts")
    _make_junction_or_symlink(junc_above, real_brain_under)
    try:
        assert _is_safe_redirection_target(str(junc_tmp / "evil.py"), hub) is False
        assert _is_safe_redirection_target(f"%TEMP%/{junc_tmp.name}/nk_diagnostics/evil.py", hub) is False
        assert ps._has_reparse_inside_temp_or_brain(str(fake_gem_brain / "evil.py")) is True
        assert _is_safe_redirection_target(str(junc_above / ".gemini" / "antigravity" / "brain" / "evil.dll"), hub) is False
    finally:
        _remove_junction_or_symlink(junc_tmp)
        _remove_junction_or_symlink(fake_gem_brain)
        _remove_junction_or_symlink(junc_above)


@pytest.mark.fast
def test_hardening_r2_b42_nt_device_namespace_and_prefix_stripping(tmp_path: Path) -> None:
    """Regressioni zero-mock hardening R2 su B-42 (namespace NT/device e strip prefix)."""
    from _internal.nk_hook_gate import path_safety as ps

    hub = tmp_path / "NK_Hub"
    (hub / "scripts").mkdir(parents=True, exist_ok=True)
    for dev_p in (r"\\?\GLOBALROOT\Device\HarddiskVolume1\Windows\x", r"\\.\PhysicalDrive0", r"\??\Device\Foo", "bad\x00path"):
        assert ps._is_nt_device_namespace(dev_p) is True
        assert ps._strip_nt_prefix(dev_p) == dev_p
        assert _is_safe_redirection_target(dev_p, hub) is False
        den = _classify_redirection_target_violation(dev_p, hub)
        assert den is not None
        assert den["decision"] == "deny"
        assert ps._is_blocked_outside_staging(Path(dev_p)) is True
    assert ps._strip_nt_prefix(r"\\?\UNC\srv\sh\f") == r"\\srv\sh\f"
    assert ps._strip_nt_prefix(r"\\?\C:\x\a") == r"C:\x\a"
    assert ps._is_nt_device_namespace(r"\\?\C:\x\a") is False
    assert ps._is_nt_device_namespace(r"\\?\é:\x\a") is True


@pytest.mark.fast
def test_hardening_r2_b43_rejects_duplicate_json_keys_in_cache_and_state(tmp_path: Path) -> None:
    """Regressione zero-mock B-43: rifiuta chiavi JSON duplicate in cache soglie e state."""
    from _internal.nk_hook_gate import pre_invocation_state as pis

    cache_p = tmp_path / "dup_cache.json"
    cache_p.write_text('{"path":"x","mtime_ns":1,"size":2,"doc":{"a":1},"path":"y"}', encoding="utf-8")
    assert pi._warm_thresholds_disk_cache(str(cache_p), "y", (1, 2)) is False
    st_dup = tmp_path / "dup_state.json"
    st_dup.write_text('{"validator_cleanroom_nudge_epoch":"2","validator_cleanroom_nudge_epoch":"9"}', encoding="utf-8")
    hyd_dup: dict[str, object] = {}
    pi._hydrate_extra_state(str(st_dup), hyd_dup)
    assert "validator_cleanroom_nudge_epoch" not in hyd_dup
    loaded_st, existed, recovered = pis._load_state_with_exists(str(st_dup))
    assert (existed, recovered, loaded_st["validator_cleanroom_nudge_epoch"]) == (True, True, "")


@pytest.mark.fast
@pytest.mark.parametrize(
    ("raw_stdin", "native_contract", "expected_token"),
    [
        ('{"hookEventName":"PreInvocation","hookEventName":"PostInvocation"}', True, "RULE-00.6-ENFORCE"),
        ("[1,2,3]", False, "STDIN-FAIL-CLOSED"),
        ('{"tokens": NaN}', False, "STDIN-FAIL-CLOSED"),
    ],
)
def test_hardening_r2_b43_read_stdin_payload_fail_closed(
    monkeypatch: pytest.MonkeyPatch, raw_stdin: str, native_contract: bool, expected_token: str,
) -> None:
    """Regressione zero-mock B-43: _read_stdin_payload fallisce closed su JSON duplicato/lista/NaN."""
    import contextlib
    import io

    monkeypatch.setattr(pi, "_read_stdin_safe", lambda **_kw: raw_stdin)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        payload, ok = pi._read_stdin_payload(native_contract=native_contract, fail_closed_event="PreInvocation")
    assert (payload, ok) == ({}, False)
    out_j = json.loads(buf.getvalue().strip())
    msg = out_j["injectSteps"][0]["systemMessage"]["systemMessage"] if native_contract else out_j["systemMessage"]
    assert expected_token in msg


@pytest.mark.fast
def test_hardening_r2_b43_transcript_and_fallback_exceptions_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regressione zero-mock B-43: eccezioni inattese in transcript/fallback emettono L0-FAIL-CLOSED."""
    import contextlib
    import io

    iso_hooks = tmp_path / "iso_hooks"
    iso_hooks.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NK_HOOKS_TEMP_DIR", str(iso_hooks))

    def _boom_cfg(*_a: object, **_k: object) -> object:
        raise RuntimeError("boom_cfg")

    def _boom_fb() -> str:
        raise RuntimeError("boom_fb")

    monkeypatch.setattr(pi, "_load_cfg_for_payload", _boom_cfg)
    buf_exc = io.StringIO()
    with contextlib.redirect_stdout(buf_exc):
        pi._evaluate_transcript_event([str(tmp_path)], str(tmp_path / "tp.jsonl"), "cid_r2_err", None, str(tmp_path), "PreInvocation", False, {})
    assert "L0-FAIL-CLOSED" in json.loads(buf_exc.getvalue().strip())["systemMessage"]

    monkeypatch.setattr(pi, "_get_hooks_temp_dir", _boom_fb)
    buf_fb = io.StringIO()
    with contextlib.redirect_stdout(buf_fb):
        pi._evaluate_fallback_no_transcript([str(tmp_path)], "cid_r2_fb", "PreInvocation", False, {})
    assert "L0-FAIL-CLOSED" in json.loads(buf_fb.getvalue().strip())["systemMessage"]


@pytest.mark.fast
def test_hardening_r2_b44_cleanroom_epoch_persistence_and_cabina_eff_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regressione zero-mock B-44: persistenza validator_cleanroom_nudge_epoch e allineamento eff_root Cabina."""
    from _internal.nk_hook_gate import pre_invocation_state as pis

    assert "validator_cleanroom_nudge_epoch" in pi._EXTRA_L0_STR_KEYS
    assert "validator_cleanroom_nudge_epoch" in pis._TRUNCATION_PRESERVE_KEYS
    assert pis._default_state()["validator_cleanroom_nudge_epoch"] == ""
    st_ok = tmp_path / "ok_state.json"
    st_ok.write_text('{"validator_cleanroom_nudge_epoch":"7"}', encoding="utf-8")
    hyd_ok: dict[str, object] = {}
    pi._hydrate_extra_state(str(st_ok), hyd_ok)
    assert hyd_ok["validator_cleanroom_nudge_epoch"] == "7"
    st_trunc = {"compaction_epoch": 1, "validator_cleanroom_nudge_epoch": "7"}
    pis._reset_state_on_truncation(st_trunc)
    assert st_trunc["validator_cleanroom_nudge_epoch"] == "7"

    cab = _make_cabina_ws(tmp_path)
    seen_roots: list[object] = []

    def _capture_l0(_tp: str, _cid: str, _hd: object, _st: object, _ep: int, root: object = None, last_prompt: object = None) -> None:
        del last_prompt
        seen_roots.append(root)

    monkeypatch.setattr(pi, "_check_l0_gate_one_shot", _capture_l0)
    pi._invoke_l0_gate("", "cid_cab_align", None, {}, 0, [str(tmp_path), str(cab)])
    assert seen_roots == [str(cab)]


@pytest.mark.fast
def test_crossos_ps_flag_and_cmd_switch_predicates() -> None:
    """Regressione cross-OS: predicati _is_ps_flag_tok e _is_cmd_switch_tok escludono path POSIX."""
    from _internal.nk_hook_gate import constants as cns

    assert (cns._is_ps_flag_tok(""), cns._is_ps_flag_tok("-x"), cns._is_ps_flag_tok("/ep"), cns._is_ps_flag_tok("/?")) == (False, True, True, True)
    assert (cns._is_ps_flag_tok("/tmp/evil.ps1"), cns._is_ps_flag_tok("/evil.ps1"), cns._is_ps_flag_tok("foo")) == (False, False, False)
    assert (cns._is_cmd_switch_tok(""), cns._is_cmd_switch_tok("/c"), cns._is_cmd_switch_tok("/v:on"), cns._is_cmd_switch_tok("/?")) == (False, True, True, True)
    assert (cns._is_cmd_switch_tok("/tmp/evil.bat"), cns._is_cmd_switch_tok("/evil.bat"), cns._is_cmd_switch_tok("-c")) == (False, False, False)


@pytest.mark.fast
def test_crossos_ps_flag_slash_values() -> None:
    """Regressione cross-OS: flag slash con valore path consentiti solo per whitelist PS esplicita."""
    from _internal.nk_hook_gate import constants as cns

    assert cns._is_ps_flag_tok("/wd:/tmp") is True
    assert cns._is_ps_flag_tok("/wd=c:\\work") is True
    assert cns._is_ps_flag_tok("/workingdirectory:/tmp/a") is True
    assert cns._is_ps_flag_tok("/foo:/bar/evil.ps1") is False
    assert cns._is_ps_flag_tok("/dir:1/git") is False
    assert cns._is_ps_flag_tok("/a=b/c.ps1") is False
    assert cns._is_ps_flag_tok("/wd/evil.ps1") is False
    assert cns._is_ps_flag_tok("/tmp/a:b.ps1") is False
    assert cns._is_ps_flag_tok("/:val") is False
    assert cns._is_ps_flag_tok("/\u00e9:x") is False


@pytest.mark.fast
def test_crossos_posix_script_paths_not_skipped_as_flags() -> None:
    """Regressione cross-OS: i path POSIX /tmp/... non vengono saltati come flag PS o switch cmd."""
    from _internal.nk_hook_gate import constants as cns, shell_parser as sp, shell_tokenize as st, shell_write_detector as swd

    assert sp._find_ps_script_idx(["pwsh", "/NoProfile", "/tmp/evil.ps1"], 1, 3) == 2
    assert sp._find_ps_script_idx(["pwsh", "/wd:/tmp", "/tmp/evil.ps1"], 1, 3) == 2
    assert sp._find_ps_script_idx(["pwsh", "-"], 1, 2) is None
    assert sp._find_cmd_script_idx(["cmd", "/q", "/tmp/evil.bat"], 1, 3) == 2
    assert cns.extract_ps_command_payload([("pwsh", "pwsh", False), ("/usr/bin/git", "/usr/bin/git", False), ("push", "push", False)], st._norm_cmd_verb)[0] == "/usr/bin/git push"
    assert cns.has_ps_stdin_flag_tokens([("pwsh", "pwsh", False), ("/tmp/ok.ps1", "/tmp/ok.ps1", False), ("-", "-", False)], st._norm_cmd_verb) is False
    assert st._extract_cmd_c_quote_aware("cmd /tmp/evil.bat /c echo hi") == ""
    assert swd._find_shell_payload_idx([("cmd", "cmd", False), ("/tmp/evil.bat", "/tmp/evil.bat", False), ("/c", "/c", False)], "cmd") is None
