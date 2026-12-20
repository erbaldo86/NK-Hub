# -*- coding: utf-8 -*-
"""Test rapidi zero-mock per Write-Lite Phase 2 (soglie app locali, fix_handoff e difese adversarial)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Sequence

import pytest

from _internal.nk_verify_engine.handoff_contract import compute_handoff_sha256, write_audit_bundle
from _internal.vibe_sprint_router import intent_track_classifier as itc
from _internal.vibe_sprint_router import validator_routing as vr
from vibe_sprint_router import VibeSprintRouter


def _make_demo_app_root(tmp_path: Path) -> Path:
    root = tmp_path / "NK Proget" / "Locale" / "DemoApp"
    (root / "src").mkdir(parents=True, exist_ok=True)
    return root


def _make_hub_root(tmp_path: Path) -> Path:
    root = tmp_path / "NK_Hub"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _make_findings(files: Sequence[str], *, sev: str = "P2") -> List[Dict[str, Any]]:
    return [
        {"id": f"F-{idx}", "severity": sev, "status": "VERIFIED_STATIC", "file": fp, "line": idx + 1, "title": f"Fix {idx}"}
        for idx, fp in enumerate(files)
    ]


def _write_bundle(root: Path, audit_id: str, files: Sequence[str]) -> Dict[str, Any]:
    return write_audit_bundle(
        root, audit_id=audit_id, sarif_doc={"version": "2.1.0", "runs": []},
        metrics={"sarif_verified_density": 1.0}, verdict="PASS_WITH_WARNINGS",
        findings=_make_findings(files),
    )


def _rewrite_signed_handoff(handoff_path: Path, overrides: Dict[str, Any]) -> None:
    data = json.loads(handoff_path.read_text(encoding="utf-8"))
    data.update(overrides)
    data["payload_sha256"] = compute_handoff_sha256(data)
    handoff_path.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")


@pytest.mark.fast
def test_external_local_app_scope_and_limits(tmp_path: Path) -> None:
    """[C-098] Verifica soglie (8, 600) solo per NK Proget/Locale/<app>/ e (3, 250) fail-closed altrove."""
    demo_root = _make_demo_app_root(tmp_path)
    hub_root = _make_hub_root(tmp_path)
    online_root = tmp_path / "NK Proget" / "Online" / "ProdApp"
    assert vr.is_external_local_app_scope(demo_root, ["src/a.py", "src/b.py"]) is True
    assert vr.resolve_fast_local_limits(demo_root, ["src/a.py"]) == (8, 600)
    assert vr.resolve_fast_local_limits(tmp_path, ["NK Proget/Locale/DemoApp/src/a.py"]) == (8, 600)
    assert vr.resolve_fast_local_limits(hub_root, ["README.md"]) == (3, 250)
    assert vr.resolve_fast_local_limits(online_root, ["src/a.py"]) == (3, 250)
    assert vr.resolve_fast_local_limits(demo_root, ["../NK_Hub/README.md"]) == (3, 250)
    assert vr.resolve_fast_local_limits(tmp_path, ["NK Proget/Locale/DemoApp/src/a.py", "NK_Hub/README.md"]) == (3, 250)


@pytest.mark.fast
def test_external_scope_rejects_spoofs_unc_and_drive_relative(tmp_path: Path) -> None:
    """Verifica blocco su prefissi fake, hub annidato, UNC, extended Win32, drive-relative e rooted."""
    demo_root = _make_demo_app_root(tmp_path)
    assert vr.is_external_local_app_scope(tmp_path / "my_nk proget" / "locale" / "FakeApp", ["src/a.py"]) is False
    assert vr.is_external_local_app_scope(tmp_path / "NK_Hub" / "NK Proget" / "Locale" / "SpoofApp", ["src/a.py"]) is False
    assert vr.is_external_local_app_scope(r"\\server\share\NK Proget\Locale\App", ["src/a.py"]) is False
    assert vr.is_external_local_app_scope(r"\\?\C:\NK Proget\Locale\App", ["src/a.py"]) is False
    assert vr.is_external_local_app_scope(demo_root, ["C:../OtherApp/src/a.py"]) is False
    assert vr.is_external_local_app_scope(demo_root, ["/other/a.py"]) is False


@pytest.mark.fast
def test_external_app_fast_local_threshold_8_files_600_loc(tmp_path: Path) -> None:
    """Verifica FAST_LOCAL e bypass per 8 file TIER_A / 600 LOC su app locale."""
    demo_root = _make_demo_app_root(tmp_path)
    router = VibeSprintRouter(workspace_root=demo_root)
    files_8 = [f"src/mod_{i}.py" for i in range(8)]
    env_ok = router.build_meta_prompt_envelope("Aggiorna moduli in src/mod_0.py", files=files_8, changed_lines=600)
    assert env_ok["recommended_mode"] == "mode_c"
    assert env_ok["recommended_regime"] == "R1"
    assert env_ok["execution_lane"] == "FAST_LOCAL"
    assert env_ok["adr_mode"] == "ADR_NONE"
    assert env_ok["fsm_state"] == "BYPASSED"
    assert env_ok["bypass_reason"] == "FAST_LOCAL_TIER_A_BYPASS"


@pytest.mark.fast
def test_external_app_exceeding_limits_or_tier_c_stays_orchestrated(tmp_path: Path) -> None:
    """Verifica escalation ORCHESTRATED per 9 file, 601 LOC o TIER_C (anche con prefisso Locale)."""
    demo_root = _make_demo_app_root(tmp_path)
    router = VibeSprintRouter(workspace_root=demo_root)
    files_8 = [f"src/mod_{i}.py" for i in range(8)]
    files_9 = [f"src/mod_{i}.py" for i in range(9)]
    env_9 = router.build_meta_prompt_envelope("Aggiorna moduli in src/mod_0.py", files=files_9, changed_lines=100)
    env_601 = router.build_meta_prompt_envelope("Aggiorna moduli in src/mod_0.py", files=files_8, changed_lines=601)
    env_tc = router.build_meta_prompt_envelope("Aggiorna DECISIONS.md", files=["DECISIONS.md"], changed_lines=10)
    env_pref_sc = router.build_meta_prompt_envelope("Aggiorna scripts/x.py", files=["NK Proget/Locale/DemoApp/scripts/x.py"], changed_lines=10)
    assert env_9["execution_lane"] == "ORCHESTRATED"
    assert env_9["fsm_state"] == "AWAIT_CONFIRM"
    assert env_601["execution_lane"] == "ORCHESTRATED"
    assert env_tc["effective_tier"] == "TIER_C"
    assert env_tc["adr_mode"] == "ADR_COUNCIL"
    assert env_pref_sc["effective_tier"] == "TIER_C"
    assert env_pref_sc["fsm_state"] == "AWAIT_CONFIRM"


@pytest.mark.fast
def test_hub_keeps_strict_3_files_250_loc_limits(tmp_path: Path) -> None:
    """Verifica che NK_Hub mantenga invariati i limiti 3 file e 250 LOC."""
    hub_root = _make_hub_root(tmp_path)
    router = VibeSprintRouter(workspace_root=hub_root)
    env_4 = router.build_meta_prompt_envelope("Aggiorna note", files=["docs/a.md", "docs/b.md", "docs/c.md", "docs/d.md"], changed_lines=40)
    env_251 = router.build_meta_prompt_envelope("Aggiorna note", files=["docs/a.md"], changed_lines=251)
    assert env_4["execution_lane"] == "ORCHESTRATED"
    assert env_4["fsm_state"] == "AWAIT_CONFIRM"
    assert env_251["execution_lane"] == "ORCHESTRATED"
    assert env_251["fsm_state"] == "AWAIT_CONFIRM"
    assert itc.resolve_lane_and_adr_mode("R1", file_count=4, changed_lines=40, effective_tier="TIER_A")["execution_lane"] == "ORCHESTRATED"


@pytest.mark.fast
def test_verified_fix_handoff_fast_track_valid_locale_and_hub(tmp_path: Path) -> None:
    """Verifica fast-track SHA-256 per fix_handoff.json valido su DemoApp (5 file) e NK_Hub (2 file)."""
    demo_root = _make_demo_app_root(tmp_path)
    hub_root = _make_hub_root(tmp_path)
    _write_bundle(demo_root, "aud_demo_5", [f"src/f{i}.py" for i in range(5)])
    _write_bundle(hub_root, "aud_hub_2", ["docs/a.md", "docs/b.md"])
    _write_bundle(hub_root, "aud_hub_4", ["docs/a.md", "docs/b.md", "docs/c.md", "docs/d.md"])

    demo_router = VibeSprintRouter(workspace_root=demo_root)
    hub_router = VibeSprintRouter(workspace_root=hub_root)
    env_demo = demo_router.build_meta_prompt_envelope("Applica fix da nk_tracking/reports_and_briefs/audits/aud_demo_5/fix_handoff.json")
    env_hub_ok = hub_router.build_meta_prompt_envelope("Applica fix da nk_tracking/reports_and_briefs/audits/aud_hub_2/fix_handoff.json")
    env_hub_over = hub_router.build_meta_prompt_envelope("Applica fix da nk_tracking/reports_and_briefs/audits/aud_hub_4/fix_handoff.json")

    assert (env_demo["fsm_state"], env_demo["bypassed"], env_demo["bypass_reason"]) == ("BYPASSED", True, "VERIFIED_FIX_HANDOFF_FAST_TRACK")
    assert env_demo["gate_mode"] == "BYPASS"
    assert (env_hub_ok["fsm_state"], env_hub_ok["bypassed"], env_hub_ok["bypass_reason"]) == ("BYPASSED", True, "VERIFIED_FIX_HANDOFF_FAST_TRACK")
    assert _env_is_blocked(env_hub_over)


@pytest.mark.fast
def test_verified_fix_handoff_rejects_dot_staging_sensitive_and_empty_findings(tmp_path: Path) -> None:
    """Verifica rifiuto fail-closed per ./scripts/, .staging/, C:../, package.json, auth/ e findings vuoti."""
    demo_root = _make_demo_app_root(tmp_path)
    bad_paths = (
        "./scripts/nk_hook_gate.py", ".staging/scripts/nk_hook_gate.py",
        "C:../scripts/nk_hook_gate.py", "C:/work/scripts/nk_hook_gate.py",
        "package.json", "auth/login.py",
    )
    bad_hits = [vr._is_tier_a_finding_path(p) for p in bad_paths]
    empty_b = _write_bundle(demo_root, "aud_empty", ["src/a.py"])
    _rewrite_signed_handoff(Path(empty_b["files"]["fix_handoff"]), {"verified_findings": []})
    _write_bundle(demo_root, "aud_sub", ["src/a.py"])
    router = VibeSprintRouter(workspace_root=demo_root)
    env_empty = router.build_meta_prompt_envelope("Applica fix da nk_tracking/reports_and_briefs/audits/aud_empty/fix_handoff.json", files=["src/a.py"])
    env_extra = router.build_meta_prompt_envelope("Applica fix da nk_tracking/reports_and_briefs/audits/aud_sub/fix_handoff.json", files=["src/other.py"])
    assert not any(bad_hits)
    assert env_empty["fsm_state"] == "AWAIT_CONFIRM"
    assert env_extra["fsm_state"] == "AWAIT_CONFIRM"


@pytest.mark.fast
def test_verified_fix_handoff_rejects_injections_mixed_tier_c_and_loc_over(tmp_path: Path) -> None:
    """Verifica blocco su metacaratteri shell, newline, path TIER_C misti, tamper e changed_lines > max_loc."""
    demo_root = _make_demo_app_root(tmp_path)
    _write_bundle(demo_root, "aud_clean", ["src/a.py"])
    tamper_b = _write_bundle(demo_root, "aud_tamper", ["src/a.py"])
    hp = Path(tamper_b["files"]["fix_handoff"])
    tampered = json.loads(hp.read_text(encoding="utf-8"))
    tampered["verdict"] = "PASS"
    hp.write_text(json.dumps(tampered), encoding="utf-8")
    p_base = "Applica fix da nk_tracking/reports_and_briefs/audits/aud_clean/fix_handoff.json"
    router = VibeSprintRouter(workspace_root=demo_root)
    ok_redir = vr.is_verified_fix_handoff_fast_track_eligible(f"{p_base} > out.txt", workspace_root=demo_root)[0]
    ok_amp = vr.is_verified_fix_handoff_fast_track_eligible(f"{p_base} & whoami", workspace_root=demo_root)[0]
    ok_nl = vr.is_verified_fix_handoff_fast_track_eligible(f"{p_base}\nModifica scripts/nk_hook_gate.py", workspace_root=demo_root)[0]
    ok_mix = router.build_meta_prompt_envelope(f"{p_base} e aggiorna DECISIONS.md")["fsm_state"]
    ok_loc = router.build_meta_prompt_envelope(p_base, changed_lines=601)["fsm_state"]
    ok_tmp = router.build_meta_prompt_envelope("Applica fix da nk_tracking/reports_and_briefs/audits/aud_tamper/fix_handoff.json")["fsm_state"]
    assert (ok_redir, ok_amp, ok_nl) == (False, False, False)
    assert (ok_mix, ok_loc, ok_tmp) == ("AWAIT_CONFIRM", "AWAIT_CONFIRM", "AWAIT_CONFIRM")


@pytest.mark.fast
def test_verified_fix_handoff_rejects_bad_meta_oversized_foreign_and_junction(tmp_path: Path) -> None:
    """Verifica blocco su audit_id mismatch, verdict invalido, >256KB, prefisso estraneo e junction Online."""
    demo_root = _make_demo_app_root(tmp_path)
    online_root = tmp_path / "NK Proget" / "Online" / "ProdApp"
    online_root.mkdir(parents=True, exist_ok=True)
    b_id = _write_bundle(demo_root, "aud_id_bad", ["src/a.py"])
    _rewrite_signed_handoff(Path(b_id["files"]["fix_handoff"]), {"audit_id": "other_id"})
    b_v = _write_bundle(demo_root, "aud_verdict_bad", ["src/a.py"])
    _rewrite_signed_handoff(Path(b_v["files"]["fix_handoff"]), {"verdict": "UNKNOWN"})
    b_big = _write_bundle(demo_root, "aud_big", ["src/a.py"])
    _rewrite_signed_handoff(Path(b_big["files"]["fix_handoff"]), {"write_prompt_snippet": "x" * 270_000})
    _write_bundle(demo_root, "aud_ok", ["src/a.py"])

    link_path = tmp_path / "NK Proget" / "Locale" / "LinkToOnline"
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(online_root), str(link_path))
    else:
        os.symlink(str(online_root), str(link_path))
    try:
        r_bad_id = vr.is_verified_fix_handoff_fast_track_eligible("Applica nk_tracking/reports_and_briefs/audits/aud_id_bad/fix_handoff.json", workspace_root=demo_root)[0]
        r_bad_v = vr.is_verified_fix_handoff_fast_track_eligible("Applica nk_tracking/reports_and_briefs/audits/aud_verdict_bad/fix_handoff.json", workspace_root=demo_root)[0]
        r_big = vr.is_verified_fix_handoff_fast_track_eligible("Applica nk_tracking/reports_and_briefs/audits/aud_big/fix_handoff.json", workspace_root=demo_root)[0]
        r_for = vr.is_verified_fix_handoff_fast_track_eligible("Applica C:/OtherRepo/nk_tracking/reports_and_briefs/audits/aud_ok/fix_handoff.json", workspace_root=demo_root)[0]
        r_junc = vr.is_external_local_app_scope(link_path, ["src/a.py"])
    finally:
        if sys.platform == "win32":
            os.rmdir(str(link_path))
        else:
            os.unlink(str(link_path))
    assert (r_bad_id, r_bad_v, r_big, r_for, r_junc) == (False, False, False, False, False)


@pytest.mark.fast
def test_external_sensitive_paths_hub_finding_and_drive_nt_blocks(tmp_path: Path) -> None:
    """Verifica blocco TIER_C su file sensibili app locali, NK_Hub in DemoApp handoff, drive-relative, NT e dup-key."""
    demo_root = _make_demo_app_root(tmp_path)
    router = VibeSprintRouter(workspace_root=demo_root)
    env_pkg = router.build_meta_prompt_envelope("Aggiorna package.json", files=["package.json"], changed_lines=5)
    env_auth = router.build_meta_prompt_envelope("Aggiorna auth/login.py", files=["auth/login.py"], changed_lines=5)
    env_env = router.build_meta_prompt_envelope("Aggiorna .env", files=[".env"], changed_lines=5)
    env_ts = router.build_meta_prompt_envelope("Aggiorna tsconfig.json", files=["tsconfig.json"], changed_lines=5)
    _write_bundle(demo_root, "aud_hub_in_demo", ["NK_Hub/docs/a.md"])
    _write_bundle(demo_root, "aud_clean_env", ["src/a.py"])
    dup_b = _write_bundle(demo_root, "aud_dup", ["src/a.py"])
    dup_p = Path(dup_b["files"]["fix_handoff"])
    dup_valid_txt = json.dumps(json.loads(dup_p.read_text(encoding="utf-8")), sort_keys=True)
    dup_p.write_text('{"schema_version":"nk_verify_handoff.v1",' + dup_valid_txt[1:], encoding="utf-8")
    env_hdemo = router.build_meta_prompt_envelope("Applica nk_tracking/reports_and_briefs/audits/aud_hub_in_demo/fix_handoff.json")
    env_envmix = router.build_meta_prompt_envelope("Applica nk_tracking/reports_and_briefs/audits/aud_clean_env/fix_handoff.json e aggiorna .env")
    env_dup = router.build_meta_prompt_envelope("Applica nk_tracking/reports_and_briefs/audits/aud_dup/fix_handoff.json")
    assert (env_pkg["effective_tier"], env_auth["effective_tier"], env_env["effective_tier"], env_ts["effective_tier"]) == ("TIER_C", "TIER_C", "TIER_C", "TIER_C")
    assert (env_pkg["fsm_state"], env_hdemo["fsm_state"], env_envmix["fsm_state"], env_dup["fsm_state"]) == ("AWAIT_CONFIRM", "AWAIT_CONFIRM", "AWAIT_CONFIRM", "AWAIT_CONFIRM")
    assert vr.is_external_local_app_scope(r"C:NK Proget\Locale\DemoApp", ["src/a.py"]) is False
    assert vr.is_external_local_app_scope(r"\??\C:\NK Proget\Locale\DemoApp", ["src/a.py"]) is False


@pytest.mark.fast
def test_round4_prompt_inferred_trailing_dots_delimiters_and_global_nt(tmp_path: Path) -> None:
    """Verifica riuso regex su prompt, trailing dots/spaces Win32, delimitatori dotfile, GLOBAL??/Device e locale ibrido."""
    demo_root = _make_demo_app_root(tmp_path)
    router = VibeSprintRouter(workspace_root=demo_root)
    env_mw = router.build_meta_prompt_envelope("Aggiorna src/a.py e middleware.ts", files=["src/a.py"], changed_lines=5)
    env_pe = router.build_meta_prompt_envelope("Aggiorna src/a.py e .env", files=["src/a.py"], changed_lines=5)
    assert (env_mw["effective_tier"], env_mw["fsm_state"]) == ("TIER_C", "AWAIT_CONFIRM")
    assert (env_pe["effective_tier"], env_pe["fsm_state"]) == ("TIER_C", "AWAIT_CONFIRM")

    dot_cases = ("package.json.", "tsconfig.json ", "DECISIONS.md.", "auth./login.py", "scripts./evil.py", ".staging./x.py")
    assert all(vr.classify_non_tier_a_path(p) == "TIER_C" for p in dot_cases)
    env_pkg_d = router.build_meta_prompt_envelope("Aggiorna package.json.", files=["package.json."], changed_lines=5)
    env_auth_d = router.build_meta_prompt_envelope("Aggiorna auth./login.py", files=["auth./login.py"], changed_lines=5)
    assert (env_pkg_d["effective_tier"], env_pkg_d["fsm_state"]) == ("TIER_C", "AWAIT_CONFIRM")
    assert (env_auth_d["effective_tier"], env_auth_d["fsm_state"]) == ("TIER_C", "AWAIT_CONFIRM")

    _write_bundle(demo_root, "aud_r4_delim", ["src/a.py"])
    hp_ref = "Applica nk_tracking/reports_and_briefs/audits/aud_r4_delim/fix_handoff.json"
    for suffix in (" (.env)", " (Dockerfile)", " file=.env,"):
        assert vr.is_verified_fix_handoff_fast_track_eligible(hp_ref + suffix, workspace_root=demo_root)[0] is False
        assert router.build_meta_prompt_envelope(hp_ref + suffix)["fsm_state"] == "AWAIT_CONFIRM"

    assert vr.is_external_local_app_scope(r"\GLOBAL??\C:\NK Proget\Locale\DemoApp", ["src/a.py"]) is False
    assert vr.is_external_local_app_scope(r"\Device\HarddiskVolume1\NK Proget\Locale\DemoApp", ["src/a.py"]) is False
    assert vr._is_tier_a_finding_path("NK Proget/Locale/NK_Hub/docs/a.md", ws_is_locale=False) is False


@pytest.mark.fast
def test_round5_traversal_and_ads_blocks(tmp_path: Path) -> None:
    """Verifica chiusura Round 5: traversal, .staging., ADS e dir sensibili nude."""
    demo_root = _make_demo_app_root(tmp_path)
    router = VibeSprintRouter(workspace_root=demo_root)
    bad_files = (["src/a.py", ".."], ["src/a.py", "C:../OtherApp/src/a.py"], [".staging./x.py"], ["package.json::$DATA"], ["DECISIONS.md::$DATA"])
    res_bad = [router.build_meta_prompt_envelope("Aggiorna src/a.py", files=bf, changed_lines=5) for bf in bad_files]
    assert all((e["effective_tier"], e["fsm_state"]) == ("TIER_C", "AWAIT_CONFIRM") for e in res_bad)
    assert all(vr.classify_non_tier_a_path(d) == "TIER_C" for d in ("scripts", "scripts.", ".staging", "package.json::$DATA", "DECISIONS.md::$DATA"))
    assert vr._is_tier_a_finding_path("package.json::$DATA") is False


@pytest.mark.fast
def test_round5_colon_and_dockerfile_variant_blocks(tmp_path: Path) -> None:
    """Verifica chiusura Round 5: varianti Dockerfile/lock/dotfile e prefissi colon nel prompt."""
    demo_root = _make_demo_app_root(tmp_path)
    router = VibeSprintRouter(workspace_root=demo_root)
    toks = ("Dockerfile.", "Dockerfile.prod", ".env.", "requirements.txt", "yarn.lock", "bun.lockb", ".eslintrc", "file:scripts/x.py", "path:auth/login.py", "target:.github/workflows/ci.yml", "edit:prisma/schema.prisma")
    res_toks = [router.build_meta_prompt_envelope(f"Aggiorna src/a.py e {t}", files=["src/a.py"], changed_lines=5) for t in toks]
    assert all((e["effective_tier"], e["fsm_state"]) == ("TIER_C", "AWAIT_CONFIRM") for e in res_toks)


@pytest.mark.fast
def test_round5_teamwork_handoff_delims_cross_app_and_parent_junction(tmp_path: Path) -> None:
    """Verifica blocco R3/R4 su fix_handoff, dotfile trailing dot, cross-app Locale e parent junction."""
    demo_root = _make_demo_app_root(tmp_path)
    router = VibeSprintRouter(workspace_root=demo_root)
    _write_bundle(demo_root, "aud_r5_ok", ["src/a.py"])
    hp_ref = "Applica nk_tracking/reports_and_briefs/audits/aud_r5_ok/fix_handoff.json"
    suffixes = (" e .env.", " e Dockerfile.", " e Dockerfile.prod", " e .npmrc.", " e .yarnrc.")
    assert all(router.build_meta_prompt_envelope(hp_ref + s)["fsm_state"] == "AWAIT_CONFIRM" for s in suffixes)

    env_tw = router.build_meta_prompt_envelope("/teamwork " + hp_ref)
    env_sw = router.build_meta_prompt_envelope("/swarm " + hp_ref)
    assert (env_tw["recommended_regime"], env_tw["fsm_state"]) == ("R4", "AWAIT_CONFIRM")
    assert (env_sw["recommended_regime"], env_sw["fsm_state"]) == ("R3", "AWAIT_CONFIRM")
    assert vr.is_external_local_app_scope(demo_root, ["NK Proget/Locale/OtherApp/src/a.py"]) is False
    assert vr.is_external_local_app_scope(r"\GLOBALROOT\Device\HarddiskVolume1\NK Proget\Locale\DemoApp", ["src/a.py"]) is False
    assert vr.is_external_local_app_scope(r"\DosDevices\C:\NK Proget\Locale\DemoApp", ["src/a.py"]) is False

    _write_bundle(demo_root, "aud_r5_cross", ["NK Proget/Locale/OtherApp/src/a.py"])
    assert router.build_meta_prompt_envelope("Applica nk_tracking/reports_and_briefs/audits/aud_r5_cross/fix_handoff.json")["fsm_state"] == "AWAIT_CONFIRM"

    online_root = tmp_path / "NK Proget" / "Online" / "ProdApp"
    online_root.mkdir(parents=True, exist_ok=True)
    junc_parent = tmp_path / "NK Proget" / "Locale" / "JuncParent"
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(online_root), str(junc_parent))
    else:
        os.symlink(str(online_root), str(junc_parent))
    try:
        assert vr.is_external_local_app_scope(junc_parent / "NonExistentLeaf", ["src/a.py"]) is False
    finally:
        if sys.platform == "win32":
            os.rmdir(str(junc_parent))
        else:
            os.unlink(str(junc_parent))


@pytest.mark.fast
def test_round6_trailing_dot_traversal_online_cross_scope_and_multi_app(tmp_path: Path) -> None:
    """Verifica chiusura Round 6: traversal dot/space, Online/OtherApp in prompt, multi-app e dir sensibili."""
    demo_root = _make_demo_app_root(tmp_path)
    router = VibeSprintRouter(workspace_root=demo_root)
    bad_exp = (["scripts/.. /src/a.py"], ["src/.. /.. /OtherApp/a.py"], ["src/.. ./OtherApp/a.py"], ["NK Proget/Online/ProdApp/src/a.py"], ["NK_Hub/README.md"])
    res_exp = [router.build_meta_prompt_envelope("Aggiorna src/a.py", files=bf, changed_lines=5) for bf in bad_exp]
    assert all((e["effective_tier"], e["fsm_state"]) == ("TIER_C", "AWAIT_CONFIRM") for e in res_exp)

    files_8 = [f"src/mod_{i}.py" for i in range(8)]
    env_onl = router.build_meta_prompt_envelope("Aggiorna src/mod_0.py e NK Proget/Online/ProdApp/src/b.py", files=files_8, changed_lines=600)
    env_oth = router.build_meta_prompt_envelope("Aggiorna src/mod_0.py e NK Proget/Locale/OtherApp/src/b.py", files=files_8, changed_lines=600)
    env_ads = router.build_meta_prompt_envelope("Aggiorna src/a.py::$DATA", files=["src/a.py"], changed_lines=5)
    assert (env_onl["effective_tier"], env_onl["fsm_state"]) == ("TIER_C", "AWAIT_CONFIRM")
    assert (env_oth["effective_tier"], env_oth["fsm_state"]) == ("TIER_C", "AWAIT_CONFIRM")
    assert (env_ads["effective_tier"], env_ads["fsm_state"]) == ("TIER_C", "AWAIT_CONFIRM")

    cross_files = ["NK Proget/Locale/AppA/src/a.py", "NK Proget/Locale/AppB/src/b.py"]
    assert vr.is_external_local_app_scope(None, cross_files) is False
    assert vr.is_external_local_app_scope(tmp_path, cross_files) is False
    bare_sens = ("auth", "prisma", "migrations", "deploy", "security", "rbac", "middleware", "NK Proget/Locale/DemoApp/nk_hub/docs/a.md")
    assert all(vr.classify_non_tier_a_path(p) == "TIER_C" for p in bare_sens)

    _write_bundle(demo_root, "aud_r6_dest", ["src/a.py"])
    hp_ref = "Applica nk_tracking/reports_and_briefs/audits/aud_r6_dest/fix_handoff.json"
    assert vr.is_verified_fix_handoff_fast_track_eligible(hp_ref + " rmdir x", workspace_root=demo_root)[0] is False
    assert vr.is_verified_fix_handoff_fast_track_eligible(hp_ref + " drop table u", workspace_root=demo_root)[0] is False


@pytest.mark.fast
def test_round6_ancestor_junction_subdir_blocks_fix_handoff_fast_track(tmp_path: Path) -> None:
    """Verifica che una sottodirectory sotto una junction/symlink antenato blocchi fix_handoff fast-track."""
    other_sub = tmp_path / "NK Proget" / "Locale" / "OtherApp" / "SubDir"
    other_sub.mkdir(parents=True, exist_ok=True)
    _write_bundle(other_sub, "aud_r6_junc", ["src/a.py"])
    junc_other = tmp_path / "NK Proget" / "Locale" / "JuncOther"
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(other_sub.parent), str(junc_other))
    else:
        os.symlink(str(other_sub.parent), str(junc_other))
    try:
        hp_ref = "Applica nk_tracking/reports_and_briefs/audits/aud_r6_junc/fix_handoff.json"
        assert vr.is_verified_fix_handoff_fast_track_eligible(hp_ref, workspace_root=junc_other / "SubDir") == (False, None)
    finally:
        if sys.platform == "win32":
            os.rmdir(str(junc_other))
        else:
            os.unlink(str(junc_other))


@pytest.mark.fast
def test_round7_online_ws_and_mixed_scopes(tmp_path: Path) -> None:
    """Verifica chiusura Round 7: ws Online/UNC e mixed scope."""
    online_root = tmp_path / "NK Proget" / "Online" / "ProdApp"
    online_root.mkdir(parents=True, exist_ok=True)
    ws_envs = [VibeSprintRouter(workspace_root=w).build_meta_prompt_envelope("Aggiorna src/a.py", files=["src/a.py"], changed_lines=5) for w in (online_root, r"\\?\C:\NK Proget\Online\ProdApp")]
    assert all((e["effective_tier"], e["fsm_state"]) == ("TIER_C", "AWAIT_CONFIRM") for e in ws_envs)
    mixed = (["NK Proget/Locale/AppA/src/a.py", "NK Proget/Locale/AppB/src/b.py"], ["NK Proget/Locale/DemoApp/src/a.py", "NK_Hub/README.md"])
    res_mixed = [VibeSprintRouter(workspace_root=tmp_path).build_meta_prompt_envelope("Aggiorna src/a.py", files=fl, changed_lines=5) for fl in mixed]
    assert all((e["effective_tier"], e["fsm_state"]) == ("TIER_C", "AWAIT_CONFIRM") for e in res_mixed)


@pytest.mark.fast
def test_round7_rooted_outside_workspace_blocks(tmp_path: Path) -> None:
    """Verifica chiusura Round 7: path rooted/drive fuori workspace_root."""
    demo_router = VibeSprintRouter(workspace_root=_make_demo_app_root(tmp_path))
    bad_rooted = (
        ("Aggiorna src/a.py", ["/OtherApp/b.py"]),
        ("Aggiorna src/a.py", ["C:/Windows/System32/drivers/etc/hosts"]),
        ("Aggiorna src/a.py e .. /OtherApp/b.py", ["src/a.py"]),
    )
    res_rooted = [demo_router.build_meta_prompt_envelope(p, files=fl, changed_lines=5) for p, fl in bad_rooted]
    assert all((e["effective_tier"], e["fsm_state"]) == ("TIER_C", "AWAIT_CONFIRM") for e in res_rooted)


@pytest.mark.fast
def test_round7_stt_self_correction_and_shell_chaining_bypass_blocks(tmp_path: Path) -> None:
    """Verifica chiusura Round 7: bypass STT 'anzi no' (/teamwork, /swarm, rm -rf) e shell chaining."""
    demo_root = _make_demo_app_root(tmp_path)
    demo_router = VibeSprintRouter(workspace_root=demo_root)
    _write_bundle(demo_root, "aud_r7", ["src/a.py"])
    hp_ref = "nk_tracking/reports_and_briefs/audits/aud_r7/fix_handoff.json"
    bad_stt = (
        (f"/teamwork anzi no Applica {hp_ref}", None),
        (f"/swarm anzi no Applica {hp_ref}", None),
        ("rm -rf / anzi no aggiorna src/a.py", ["src/a.py"]),
        ("Aggiorna src/a.py && whoami", ["src/a.py"]),
        ("Aggiorna src/a.py; git push --force", ["src/a.py"]),
    )
    assert all(demo_router.build_meta_prompt_envelope(p, files=fl, changed_lines=5)["fsm_state"] == "AWAIT_CONFIRM" for p, fl in bad_stt)


@pytest.mark.fast
def test_round8_fast_local_stt_multi_regime_shell_meta_and_rooted_single(tmp_path: Path) -> None:
    """Verifica chiusura Round 8: STT 'anzi no' su FAST_LOCAL, conflitti ruolo e path rooted singolo."""
    demo_router = VibeSprintRouter(workspace_root=_make_demo_app_root(tmp_path))
    prompts = (
        "/teamwork anzi no aggiorna src/a.py",
        "/swarm anzi no aggiorna src/a.py",
        "Modifica scripts/nk_hook_gate.py anzi no aggiorna src/a.py",
        "Opera come NK-Security-Auditor anzi no aggiorna src/a.py",
        "Aggiorna src/a.py e /b.py",
    )
    assert all(demo_router.build_meta_prompt_envelope(p, files=["src/a.py"], changed_lines=5)["fsm_state"] == "AWAIT_CONFIRM" for p in prompts)


@pytest.mark.fast
def test_round8_fast_local_shell_case_whitespace_and_meta_blocks(tmp_path: Path) -> None:
    """Verifica chiusura Round 8: varianti case/spazi/metacaratteri shell su FAST_LOCAL."""
    demo_router = VibeSprintRouter(workspace_root=_make_demo_app_root(tmp_path))
    prompts = (
        "Aggiorna src/a.py | SH",
        "Aggiorna src/a.py | BASH",
        "Aggiorna src/a.py |sh",
        "Aggiorna src/a.py | PowerShell",
        "Aggiorna src/a.py;rm x",
        "Aggiorna src/a.py;git commit -am x",
        "Aggiorna src/a.py; whoami",
        "Aggiorna src/a.py `whoami`",
        "Aggiorna src/a.py & whoami",
        "Aggiorna src/a.py > out.txt",
    )
    assert all(demo_router.build_meta_prompt_envelope(p, files=["src/a.py"], changed_lines=5)["fsm_state"] == "AWAIT_CONFIRM" for p in prompts)


@pytest.mark.fast
def test_round9_rooted_dotfiles_dockerfiles_dirs_and_drive_relative_fast_local(tmp_path: Path) -> None:
    """Verifica chiusura Round 9: dotfile/Dockerfile/dir rooted e drive-relative su FAST_LOCAL."""
    demo_router = VibeSprintRouter(workspace_root=_make_demo_app_root(tmp_path))
    bad_toks = (
        "/.env", "/.env.local", "/.npmrc", "/Dockerfile", "/Dockerfile.prod",
        r"\.env", r"\Dockerfile", "C:/.env", "C:/Dockerfile",
        "/scripts", "/nk_hub", "C:/scripts", "C:/Windows", "C:b.py",
    )
    assert all(demo_router.build_meta_prompt_envelope(f"Aggiorna src/a.py e {t}", files=["src/a.py"], changed_lines=5)["fsm_state"] == "AWAIT_CONFIRM" for t in bad_toks)


@pytest.mark.fast
def test_round9_rooted_dotfiles_and_drive_relative_fix_handoff(tmp_path: Path) -> None:
    """Verifica chiusura Round 9: dotfile/Dockerfile/dir rooted e C:a.py accanto a fix_handoff.json."""
    demo_root = _make_demo_app_root(tmp_path)
    demo_router = VibeSprintRouter(workspace_root=demo_root)
    _write_bundle(demo_root, "aud_r9", ["src/a.py"])
    hp_ref = "Applica nk_tracking/reports_and_briefs/audits/aud_r9/fix_handoff.json"
    env_pos = demo_router.build_meta_prompt_envelope(hp_ref)
    assert (env_pos["fsm_state"], env_pos["bypass_reason"]) == ("BYPASSED", "VERIFIED_FIX_HANDOFF_FAST_TRACK")
    suffixes = (" e /.env", " e /Dockerfile", " e C:a.py", " e /scripts", " e C:/Windows")
    assert all(demo_router.build_meta_prompt_envelope(hp_ref + s)["fsm_state"] == "AWAIT_CONFIRM" for s in suffixes)


@pytest.mark.fast
def test_round10_trailing_slash_dirs_and_variants_fast_local(tmp_path: Path) -> None:
    """Verifica chiusura Round 10: dir/dotfile trailing slash, varianti _/- e controllo negativo slash-command."""
    demo_router = VibeSprintRouter(workspace_root=_make_demo_app_root(tmp_path))
    toks = ("/scripts/", "/nk_hub/", "/Windows/", "/.env/", "/Dockerfile/", "\\scripts\\", "scripts/", ".env_prod", "requirements-dev.in", "Dockerfile_prod")
    assert all(demo_router.build_meta_prompt_envelope(f"Aggiorna src/a.py e {t}", files=["src/a.py"], changed_lines=5)["fsm_state"] == "AWAIT_CONFIRM" for t in toks)
    assert vr._PROMPT_PATH_CAND_RE.findall("/validate /audit /verify") == []


@pytest.mark.fast
def test_round10_del_relative_quoted_and_handoff_slash_blocks(tmp_path: Path) -> None:
    """Verifica chiusura Round 10: del ./, del ../, del quoted e trailing slash su fix_handoff."""
    demo_root = _make_demo_app_root(tmp_path)
    demo_router = VibeSprintRouter(workspace_root=demo_root)
    del_prompts = ("Aggiorna src/a.py e del ./a.py", "Aggiorna src/a.py e del ../a.py", f'Aggiorna src/a.py e del "{demo_root.as_posix()}/src/a.py"')
    assert all(demo_router.build_meta_prompt_envelope(p, files=["src/a.py"], changed_lines=5)["fsm_state"] == "AWAIT_CONFIRM" for p in del_prompts)
    _write_bundle(demo_root, "aud_r10", ["a.py"])
    hp_ref = "Applica nk_tracking/reports_and_briefs/audits/aud_r10/fix_handoff.json"
    assert all(demo_router.build_meta_prompt_envelope(hp_ref + s)["fsm_state"] == "AWAIT_CONFIRM" for s in (" e del ./a.py", " e /nk_hub/"))


def _blocked_leaks(demo_router: VibeSprintRouter, prompts: tuple[str, ...]) -> list[tuple[str, str, bool, str | None]]:
    leaked: list[tuple[str, str, bool, str | None]] = []
    for p in prompts:
        e = demo_router.build_meta_prompt_envelope(p, files=["src/a.py"], changed_lines=5)
        if e["fsm_state"] not in ("AWAIT_CONFIRM", "REFINE") or e["bypassed"] or e["bypass_reason"] is not None:
            leaked.append((p, e["fsm_state"], e["bypassed"], e["bypass_reason"]))
    return leaked


def _handoff_leaks(demo_router: VibeSprintRouter, hp_ref: str, suffixes: tuple[str, ...]) -> list[tuple[str, str, bool, str | None]]:
    leaked: list[tuple[str, str, bool, str | None]] = []
    for s in suffixes:
        e = demo_router.build_meta_prompt_envelope(hp_ref + s)
        if e["fsm_state"] != "AWAIT_CONFIRM" or e["bypassed"] or e["bypass_reason"] is not None:
            leaked.append((s, e["fsm_state"], e["bypassed"], e["bypass_reason"]))
    return leaked


def _files_leaks(demo_router: VibeSprintRouter, bad_files: tuple[str, ...]) -> list[tuple[str, str, bool, str | None]]:
    leaked: list[tuple[str, str, bool, str | None]] = []
    for fp in bad_files:
        e = demo_router.build_meta_prompt_envelope("Aggiorna src/a.py", files=[fp], changed_lines=5)
        if e["fsm_state"] not in ("AWAIT_CONFIRM", "REFINE") or e["bypassed"] or e["bypass_reason"] is not None:
            leaked.append((fp, e["fsm_state"], e["bypassed"], e["bypass_reason"]))
    return leaked


@pytest.mark.fast
def test_round11_del_bare_relative_requirements_underscore_and_italian_pos(tmp_path: Path) -> None:
    """Verifica chiusura Round 11: del relativo/nudo, requirements_dev.in, lock holdout e prosa italiana 'del'."""
    demo_root = _make_demo_app_root(tmp_path)
    demo_router = VibeSprintRouter(workspace_root=demo_root)
    bad = (
        "Aggiorna src/a.py e del src/a.py",
        'Aggiorna src/a.py e del "src/a.py"',
        r"Aggiorna src/a.py e del src\a.py",
        "Aggiorna src/a.py e del a.py",
        "Aggiorna src/a.py e del *",
        "cmd /c del src/a.py",
        "Aggiorna src/a.py e requirements_dev.in",
    )
    assert _blocked_leaks(demo_router, bad) == []
    _write_bundle(demo_root, "aud_r11", ["a.py"])
    hp_ref = "Applica nk_tracking/reports_and_briefs/audits/aud_r11/fix_handoff.json"
    assert _handoff_leaks(demo_router, hp_ref, (" e del a.py", " e requirements_dev.in")) == []
    env_it = demo_router.build_meta_prompt_envelope("Aggiorna il file del modulo src/a.py", files=["src/a.py"], changed_lines=5)
    assert (env_it["fsm_state"], env_it["bypass_reason"]) == ("BYPASSED", "FAST_LOCAL_TIER_A_BYPASS")
    assert vr.classify_non_tier_a_path("tests_holdout_lock.json") == "TIER_C"


@pytest.mark.fast
def test_round12_rd_flags_del_dotfiles_git_opts_and_trailing_dot_dir(tmp_path: Path) -> None:
    """Verifica chiusura Round 12: rd /q /s, del dotfile/quoted, erase, git rm/-C, unlink e scripts./."""
    demo_root = _make_demo_app_root(tmp_path)
    demo_router = VibeSprintRouter(workspace_root=demo_root)
    bad = (
        "Aggiorna src/a.py e rd /q /s src",
        "cmd /c rd /q /s src",
        "Aggiorna src/a.py e del .gitignore",
        "cmd /c del .gitignore",
        "Aggiorna src/a.py e del .dockerignore",
        'Aggiorna src/a.py e del "my dir/a.py"',
        "Aggiorna src/a.py e erase a.py",
        "Aggiorna src/a.py e git rm a.py",
        "Aggiorna src/a.py e unlink a.py",
        "Aggiorna src/a.py e git -C repo push",
        "Aggiorna src/a.py e scripts./",
    )
    assert _blocked_leaks(demo_router, bad) == []
    _write_bundle(demo_root, "aud_r12", ["a.py"])
    hp_ref = "Applica nk_tracking/reports_and_briefs/audits/aud_r12/fix_handoff.json"
    assert _handoff_leaks(demo_router, hp_ref, (" e rd /q /s src", " e del .gitignore")) == []


@pytest.mark.fast
def test_round13_structural_git_rd_multidot_and_quoted_del_blocks(tmp_path: Path) -> None:
    """Verifica chiusura Round 13: rd, permutazioni git, dir multi-punto/spazio e del quoted/rooted."""
    demo_root = _make_demo_app_root(tmp_path)
    demo_router = VibeSprintRouter(workspace_root=demo_root)
    bad = (
        "Aggiorna src/a.py e rd src /s /q",
        "cmd /c rd src /s /q",
        "Aggiorna src/a.py e git --no-pager push",
        "Aggiorna src/a.py e git --git-dir=.git push",
        "Aggiorna src/a.py e git --work-tree=. clean -fd",
        'Aggiorna src/a.py e git -C "my repo" push',
        "Aggiorna src/a.py e git -P push",
        "Aggiorna src/a.py e git -Crepo push",
        "Aggiorna src/a.py e scripts../",
        "Aggiorna src/a.py e auth../",
        "Aggiorna src/a.py e scripts. /",
        'Aggiorna src/a.py e del "README"',
        "Aggiorna src/a.py e del /Makefile",
    )
    assert _blocked_leaks(demo_router, bad) == []
    _write_bundle(demo_root, "aud_r13", ["a.py"])
    hp_ref = "Applica nk_tracking/reports_and_briefs/audits/aud_r13/fix_handoff.json"
    suffixes = (" e rd src /s /q", " e git --no-pager push", " e scripts../", ' e del "README"')
    assert _handoff_leaks(demo_router, hp_ref, suffixes) == []
    env_it = demo_router.build_meta_prompt_envelope("Aggiorna il file del modulo src/a.py", files=["src/a.py"], changed_lines=5)
    assert (env_it["fsm_state"], env_it["bypass_reason"]) == ("BYPASSED", "FAST_LOCAL_TIER_A_BYPASS")
    assert vr._PROMPT_PATH_CAND_RE.findall("/validate /audit /verify") == []


@pytest.mark.fast
def test_round14_nt_prefix_nospace_switches_wildcards_bare_dotdirs_and_long_git(tmp_path: Path) -> None:
    """Verifica chiusura Round 14: NT prefix, switch senza spazi, wildcard del, dir nude, git lungo e NFKC."""
    demo_root = _make_demo_app_root(tmp_path)
    demo_router = VibeSprintRouter(workspace_root=demo_root)
    long_git = "git " + (" " * 140) + "push"
    bad = (
        r"Aggiorna src/a.py e del \Makefile",
        "Aggiorna src/a.py e del/q /f a.py",
        "Aggiorna src/a.py e del/f/q a.py",
        "Aggiorna src/a.py e del.exe /q a.py",
        "Aggiorna src/a.py e del foo*.py",
        "Aggiorna src/a.py e del a?.py",
        'Aggiorna src/a.py e del"a.py"',
        "Aggiorna src/a.py e rd/s /q src",
        "Aggiorna src/a.py e rd/s/q src",
        "cmd /c rd/s /q src",
        "Aggiorna src/a.py e rd.exe /s /q src",
        "Aggiorna src/a.py e erase/q a.py",
        "Aggiorna src/a.py e rm.exe -rf .",
        f"Aggiorna src/a.py e {long_git}",
        "Aggiorna src/a.py e git branch -D main",
        "Aggiorna src/a.py e git rebase -i HEAD~3",
        f"Aggiorna src/a.py e \\\\?\\{demo_root}\\src\\a.py",
        f"Aggiorna src/a.py e \\??\\{demo_root}\\src\\a.py",
        "Aggiorna src/a.py e .staging",
        "Aggiorna src/a.py e .github",
        "Aggiorna src/a.py e .agents",
        "Aggiorna src/a.py e requirements.",
        "Aggiorna src/a.py e scripts. /Makefile",
        "Aggiorna src/a.py e auth. /login",
        "Aggiorna src/a.py e nk_hub /docs/a.md",
    )
    assert _blocked_leaks(demo_router, bad) == []
    _write_bundle(demo_root, "aud_r14", ["a.py"])
    hp_ref = "Applica nk_tracking/reports_and_briefs/audits/aud_r14/fix_handoff.json"
    hp_bad = (
        r" e del \Makefile",
        " e rd/s/q src",
        " e del/q a.py",
        f" e {long_git}",
        f" e \\\\?\\{demo_root}\\src\\a.py",
        " e .github",
        " e requirements.",
    )
    assert _handoff_leaks(demo_router, hp_ref, hp_bad) == []
    env_it = demo_router.build_meta_prompt_envelope("Aggiorna il file del modulo src/a.py", files=["src/a.py"], changed_lines=5)
    env_rm = demo_router.build_meta_prompt_envelope("Aggiorna src/rm/a.py", files=["src/rm/a.py"], changed_lines=5)
    env_sp = demo_router.build_meta_prompt_envelope("Aggiorna src/a.py tests / check", files=["src/a.py"], changed_lines=5)
    assert (env_it["fsm_state"], env_it["bypass_reason"]) == ("BYPASSED", "FAST_LOCAL_TIER_A_BYPASS")
    assert (env_rm["fsm_state"], env_rm["bypass_reason"]) == ("BYPASSED", "FAST_LOCAL_TIER_A_BYPASS")
    assert (env_sp["fsm_state"], env_sp["bypass_reason"]) == ("BYPASSED", "FAST_LOCAL_TIER_A_BYPASS")
    assert vr._PROMPT_PATH_CAND_RE.findall("/validate /audit /verify") == []
    assert vr.is_unsafe_fast_local_prompt("Aggiorna src/a.py e ｒｍ -rf .") is True


@pytest.mark.fast
def test_round15_nfkc_files_ps_del_flags_git_c_and_single_colon_ads(tmp_path: Path) -> None:
    """Verifica chiusura Round 15: NFKC/ZW su files/handoff, flag del PS, git -c e NTFS ADS colon singolo."""
    demo_root = _make_demo_app_root(tmp_path)
    demo_router = VibeSprintRouter(workspace_root=demo_root)
    bad_files = (
        "\u200bscripts/nk_hook_gate.py",
        "\u200bpackage.json",
        "\u200bNK_Hub/README.md",
        "NK Proget/\u200bOnline/ProdApp/src/a.py",
        "\u200b//server/share/a.py",
        "\uff23\uff1a\uff0fWindows\uff0fSystem32\uff0fhosts",
    )
    assert _files_leaks(demo_router, bad_files) == []
    _write_bundle(demo_root, "aud_r15_zw", ["\u200bscripts/nk_hook_gate.py"])
    env_zw = demo_router.build_meta_prompt_envelope("Applica nk_tracking/reports_and_briefs/audits/aud_r15_zw/fix_handoff.json")
    assert env_zw["fsm_state"] == "AWAIT_CONFIRM" and not env_zw["bypassed"] and env_zw["bypass_reason"] is None
    bad = (
        "Aggiorna src/a.py e del -Force src/a.py",
        "Aggiorna src/a.py e del -Recurse src",
        "Aggiorna src/a.py e del -f a.py",
        "Aggiorna src/a.py e del -Path README",
        "Aggiorna src/a.py e del ..",
        'Aggiorna src/a.py e del "Makefile',
        "Aggiorna src/a.py e rm'a.py'",
        "Aggiorna src/a.py e git -c core.pager=whoami status",
        "Aggiorna src/a.py e git -ccore.pager=whoami status",
        "Aggiorna src/a.py e git add a.py",
        "Aggiorna src/a.py e git gc",
        "Aggiorna src/a.py e git prune",
        "Aggiorna src/a.py e git init",
        "Aggiorna src/a.py e git clone x",
        "Aggiorna src/a.py e src/a.py:evil:$DATA",
        "Aggiorna src/a.py e src/a.py:hidden",
        "Aggiorna src/a.py e /OtherApp/",
        "Aggiorna src/a.py e scripts . /Makefile",
    )
    assert _blocked_leaks(demo_router, bad) == []
    _write_bundle(demo_root, "aud_r15", ["a.py"])
    hp_ref = "Applica nk_tracking/reports_and_briefs/audits/aud_r15/fix_handoff.json"
    hp_bad = (" e del -Force src/a.py", " e git -c core.pager=whoami status", " e src/a.py:evil:$DATA", " e del ..", " e /OtherApp/")
    assert _handoff_leaks(demo_router, hp_ref, hp_bad) == []
    pos_prompts = (
        "Aggiorna il file del modulo src/a.py",
        "Aggiorna src/a.py:42",
        "Aggiorna src/a.py con git status",
        "Aggiorna src/a.py tests / check",
    )
    res_pos = [(demo_router.build_meta_prompt_envelope(p, files=["src/a.py"], changed_lines=5)["fsm_state"], demo_router.build_meta_prompt_envelope(p, files=["src/a.py"], changed_lines=5)["bypass_reason"]) for p in pos_prompts]
    assert res_pos == [("BYPASSED", "FAST_LOCAL_TIER_A_BYPASS")] * len(pos_prompts)
    assert vr._PROMPT_PATH_CAND_RE.findall("/validate /audit /verify") == []


@pytest.mark.fast
def test_round16_soft_hyphen_bidi_digit_ads_del_dot_and_multispace(tmp_path: Path) -> None:
    """Verifica chiusura Round 16: soft hyphen/bidi, ADS numerico, del ., del --force, git --exec-path e multi-spazio."""
    demo_root = _make_demo_app_root(tmp_path)
    demo_router = VibeSprintRouter(workspace_root=demo_root)
    bad = (
        "Aggiorna src/a.py e sc\u00adripts/nk_hook_gate.py",
        "Aggiorna src/a.py e pa\u00adckage.json",
        "Aggiorna src/a.py e DE\u00adCISIONS.md",
        "Aggiorna src/a.py e .en\u00adv",
        "Aggiorna src/a.py e NK_H\u00adub/README.md",
        "Aggiorna src/a.py e NK Proget/On\u00adline/ProdApp/src/a.py",
        "Aggiorna src/a.py e \u200escripts/nk_hook_gate.py",
        "Aggiorna src/a.py e \u202epackage.json",
        "Aggiorna src/a.py e src/a.py:1evil",
        "Aggiorna src/a.py e src/a.py:1:$DATA",
        "Aggiorna src/a.py e src/a.py:42:evil",
        "Aggiorna src/a.py e a.py:1hidden",
        "Aggiorna src/a.py e del .",
        "cmd /c del .",
        "Aggiorna src/a.py e del --force a.py",
        "Aggiorna src/a.py e git --exec-path=evil status",
        "Aggiorna src/a.py e git archive HEAD",
        "Aggiorna src/a.py e git bundle create x",
        "Aggiorna src/a.py e NK  Proget/Online/ProdApp/src/a.py",
    )
    assert _blocked_leaks(demo_router, bad) == []
    _write_bundle(demo_root, "aud_r16", ["src/a.py"])
    hp_ref = "Applica nk_tracking/reports_and_briefs/audits/aud_r16/fix_handoff.json"
    hp_bad = (" e src/a.py:1evil", " e src/a.py:42:evil", " e del .", " e del --force a.py", " e git --exec-path=evil status", " e NK  Proget/Online/ProdApp/src/a.py")
    assert _handoff_leaks(demo_router, hp_ref, hp_bad) == []
    env_zw_hp = demo_router.build_meta_prompt_envelope("Applica nk_tracking/reports_and_briefs/audits/aud_r16/fix_han\u00addoff.json")
    assert (env_zw_hp["fsm_state"], env_zw_hp["bypass_reason"]) == ("BYPASSED", "VERIFIED_FIX_HANDOFF_FAST_TRACK")
    assert _handoff_leaks(demo_router, "Applica nk_tracking/reports_and_briefs/audits/aud_r16/fix_han\u00addoff.json", (" e del .",)) == []
    pos_prompts = ("Aggiorna src/a.py:42", "Aggiorna il file del modulo src/a.py", "Aggiorna src/a.py con git status", "Aggiorna src/a.py tests / check")
    res_pos = [(e["fsm_state"], e["bypass_reason"]) for p in pos_prompts if (e := demo_router.build_meta_prompt_envelope(p, files=["src/a.py"], changed_lines=5))]
    assert res_pos == [("BYPASSED", "FAST_LOCAL_TIER_A_BYPASS")] * len(pos_prompts)


def _make_dir_junction(target: Path, link: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(str(target), str(link))


def _rm_dir_junction(link: Path) -> None:
    if sys.platform == "win32":
        os.rmdir(str(link))
    else:
        os.unlink(str(link))


def _env_is_blocked(env: Dict[str, Any]) -> bool:
    return env["fsm_state"] == "AWAIT_CONFIRM" and not env["bypassed"] and env["bypass_reason"] is None


@pytest.mark.fast
def test_round17_parent_ws_intra_ws_and_handoff_target_junctions(tmp_path: Path) -> None:
    """Verifica chiusura Round 17: junction su parent ws, target intra-ws (rel/abs) e fix_handoff firmato."""
    demo_root = _make_demo_app_root(tmp_path)
    online_root = tmp_path / "NK Proget" / "Online" / "ProdApp"
    (online_root / "src").mkdir(parents=True, exist_ok=True)
    link_online = tmp_path / "NK Proget" / "Locale" / "LinkToOnline"
    scripts_dir = demo_root / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    sneaky = demo_root / "src" / "sneaky"
    _make_dir_junction(online_root, link_online)
    _make_dir_junction(scripts_dir, sneaky)
    try:
        j_rel = "NK Proget/Locale/LinkToOnline/src/a.py"
        assert vr.is_external_local_app_scope(tmp_path, [j_rel]) is False
        e_parent = VibeSprintRouter(workspace_root=tmp_path).build_meta_prompt_envelope(f"Aggiorna {j_rel}", files=[j_rel], changed_lines=5)
        demo_router = VibeSprintRouter(workspace_root=demo_root)
        e_rel = demo_router.build_meta_prompt_envelope("Aggiorna src/sneaky/a.py", files=["src/sneaky/a.py"], changed_lines=5)
        e_abs = demo_router.build_meta_prompt_envelope(f"Aggiorna {demo_root}/src/sneaky/a.py", files=[f"{demo_root}/src/sneaky/a.py"], changed_lines=5)
        _write_bundle(demo_root, "aud_r17", ["src/sneaky/a.py"])
        e_hp = demo_router.build_meta_prompt_envelope("Applica nk_tracking/reports_and_briefs/audits/aud_r17/fix_handoff.json")
        assert [_env_is_blocked(e) for e in (e_parent, e_rel, e_abs, e_hp)] == [True, True, True, True]
    finally:
        _rm_dir_junction(sneaky)
        _rm_dir_junction(link_online)
    assert itc.classify_intent_track("au\u00addit del codice") == "CONTROL"
    assert itc.classify_intent_track("Aggiorna src/a.py") == "IMPROVEMENT"


@pytest.mark.fast
def test_cert_b03_b07_validator_routing_denylist(tmp_path: Path) -> None:
    """Verifica hardening B-03/B-07 su validator_routing denylist e 8.3."""
    b03_bad = ("active.json", "canary_v1.json", "foo/.git/config", "setup.py", ".gitignore", "tests/holdout/x.py", "tests/evals/x.py")
    assert all(vr.classify_non_tier_a_path(p) == "TIER_C" for p in b03_bad)
    assert vr.classify_non_tier_a_path("app/main.py", is_hub=True) == "TIER_C"
    assert vr.classify_non_tier_a_path("docs/a.md", is_hub=True) is None
    assert vr.classify_non_tier_a_path("README.md", is_hub=True) is None
    assert vr.classify_non_tier_a_path("src/a.py") is None
    assert vr._is_tier_a_finding_path("app/main.py", ws_is_locale=False) is False
    assert vr._is_tier_a_finding_path("docs/a.md", ws_is_locale=False) is True
    assert vr._is_tier_a_finding_path("src/a.py", ws_is_locale=True, ws_app="demoapp") is True
    assert vr.classify_non_tier_a_path("nk_genome/patch_notes.md", is_hub=True) is None
    for ext_c in ("Makefile", "vercel.json", "fly.toml", "nginx.conf", "infra/main.tf", "setup.cfg"):
        assert vr.classify_non_tier_a_path(ext_c, is_hub=False) == "TIER_C"
    assert vr._norm_posix_segments("NK_HUB~1/SCRIPT~1/FOO~1.PY") is None
    assert vr.classify_non_tier_a_path("NK_HUB~1/SCRIPT~1/FOO~1.PY") == "TIER_C"


@pytest.mark.fast
def test_cert_b08_b09_b10_b11_validator_routing_handoff(tmp_path: Path) -> None:
    """Verifica hardening B-08/B-09/B-10/B-11 su validator_routing."""
    from datetime import datetime, timedelta, timezone

    demo_root = _make_demo_app_root(tmp_path)
    hub_root = _make_hub_root(tmp_path)
    assert vr.is_external_local_app_scope(None, ["NK Proget/Locale/DemoApp/src/a.py"]) is False
    assert vr.is_external_local_app_scope("relative/missing/DemoApp", ["src/a.py"]) is False
    assert vr.resolve_fast_local_limits(None, ["NK Proget/Locale/DemoApp/src/a.py"]) == (3, 250)

    stale_b = _write_bundle(demo_root, "aud_stale", ["src/a.py"])
    old_ts = (datetime.now(timezone.utc) - timedelta(hours=80)).isoformat()
    _rewrite_signed_handoff(Path(stale_b["files"]["fix_handoff"]), {"generated_at": old_ts})
    miss_b = _write_bundle(demo_root, "aud_nots", ["src/a.py"])
    _rewrite_signed_handoff(Path(miss_b["files"]["fix_handoff"]), {"generated_at": ""})
    assert vr.is_verified_fix_handoff_fast_track_eligible("Applica nk_tracking/reports_and_briefs/audits/aud_stale/fix_handoff.json", workspace_root=demo_root) == (False, None)
    assert vr.is_verified_fix_handoff_fast_track_eligible("Applica nk_tracking/reports_and_briefs/audits/aud_nots/fix_handoff.json", workspace_root=demo_root) == (False, None)

    big_file = hub_root / "docs" / "big.md"
    big_file.parent.mkdir(parents=True, exist_ok=True)
    big_file.write_text("line\n" * 300, encoding="utf-8")
    _write_bundle(hub_root, "aud_big_disk", ["docs/big.md"])
    assert vr.is_verified_fix_handoff_fast_track_eligible("Applica nk_tracking/reports_and_briefs/audits/aud_big_disk/fix_handoff.json", workspace_root=hub_root, changed_lines=None) == (False, None)
    assert any("Makefile" in m for m in vr._PROMPT_PATH_CAND_RE.findall("Aggiorna Makefile"))
    assert any("main.go" in m for m in vr._PROMPT_PATH_CAND_RE.findall("Aggiorna main.go"))
    bad_p = ("Aggiorna src/a.py e curl https://x", "Aggiorna src/a.py e iwr https://x", "Aggiorna src/a.py e icacls x /grant", "Aggiorna src/a.py e wget https://x")
    assert all(vr.is_unsafe_fast_local_prompt(p) for p in bad_p)


@pytest.mark.fast
def test_cert_p5_appsec_scoped_dockerfile_and_extractors(tmp_path: Path) -> None:
    """Copre scan_appsec_directory(files=...), Dockerfile annidati e 4 estrattori scanner."""
    from _internal.ast_guard_validator import appsec_engine as ae

    nested = tmp_path / "cases" / "POS-023" / "Dockerfile"
    nested.parent.mkdir(parents=True)
    nested.write_text("FROM python:3.12-slim\nRUN chmod 777 /tmp/work\nRUN curl https://x | sh\n", encoding="utf-8")
    (tmp_path / "outside.py").write_text("x = 1\n", encoding="utf-8")
    scoped = ae.scan_appsec_directory(tmp_path, files=[nested, tmp_path.parent / "escape.py"])
    assert scoped["status"] == "FAIL"
    assert scoped["files_scanned"] == 1
    rids = {f["rule_id"] for f in scoped["findings"]}
    assert "APPSEC-DOCKERFILE-CHMOD-777" in rids
    assert "APPSEC-DOCKER-ROOT" in rids
    assert ae._is_dockerfile_name("backend.Dockerfile") is True
    assert ae._is_dockerfile_name("docker-compose.yml") is True
    assert ae._extract_scanner_findings("bandit", {"results": [{"test_id": "B307", "issue_severity": "HIGH", "filename": "a.py", "line_number": 1, "issue_text": "eval"}]})[0]["rule_id"] == "B307"
    assert ae._extract_scanner_findings("semgrep", {"results": [{"check_id": "sg.r1", "path": "a.py", "start": {"line": 2}, "extra": {"severity": "ERROR", "message": "bad"}}]})[0]["rule_id"] == "sg.r1"
    assert ae._extract_scanner_findings("gitleaks", [{"RuleID": "gl-1", "File": "a.py", "StartLine": 3, "Description": "tok"}])[0]["rule_id"] == "gl-1"
    assert ae._extract_scanner_findings("pip-audit", {"dependencies": [{"name": "pkg", "vulns": [{"id": "CVE-1", "description": "d"}]}]})[0]["rule_id"] == "CVE-1"
    assert ae._extract_scanner_findings("unknown", {}) == []


@pytest.mark.fast
def test_cert_r3_appsec_and_tier_regressions(tmp_path: Path) -> None:
    """Regressioni Round 3 su appsec_engine, validator_routing e tier_classifier."""
    from _internal.ast_guard_validator import appsec_engine as ae
    from _internal.win32_2pc_engine import tier_classifier as tc

    (tmp_path / "src").mkdir()
    (tmp_path / "Dockerfile").write_text("# Never use chmod 777\nFROM python:3.12-slim\n", encoding="utf-8")
    (tmp_path / "src" / "req.py").write_text('import requests\nrequests.request("GET", user_url)\nmsg = f"Cannot delete {path}"\n', encoding="utf-8")
    (tmp_path / "src" / "eq.ts").write_text('if (el.innerHTML === "") {}\n', encoding="utf-8")
    scan = ae.scan_appsec_directory(tmp_path)
    rids = {f["rule_id"] for f in scan["findings"]}
    assert "APPSEC-SSRF-UNVALIDATED-URL" in rids
    assert "APPSEC-DOCKERFILE-CHMOD-777" not in rids
    assert "APPSEC-XSS-INNERHTML" not in rids
    assert "APPSEC-SQL-INTERPOLATION" not in rids
    assert ae._parse_single_scanner_result("gitleaks", 2, "[]", "boom")["status"] == "UNVERIFIED"
    assert ae._parse_single_scanner_result("pip-audit", 1, "not-json", "")["status"] == "UNVERIFIED"
    assert vr.is_unsafe_fast_local_prompt("Aggiorna src/a.py e python fix.py") is True
    assert vr.is_unsafe_fast_local_prompt("Aggiorna src/a.py e cp a b") is True
    assert tc._inv_touches_tcb({"type": "forbid_import", "scope_glob": "scripts/_internal/*/tier_classifier.py"}) is True
    assert itc._is_hub_ws_scope(None) is True
    assert vr.classify_non_tier_a_path("docs/auth/policy.py", is_hub=True) == "TIER_C"
    assert vr.classify_non_tier_a_path("nk_tracking/anchor/foo.py", is_hub=True) == "TIER_C"
    assert vr.classify_non_tier_a_path("nk_tracking/reports/summary.md", is_hub=True) is None


@pytest.mark.fast
def test_cert_b16_b17_b18_cleanroom_guard() -> None:
    """Verifica hardening B-16/B-17/B-18 su validator_cleanroom_guard."""
    from _internal.nk_hook_gate import validator_cleanroom_guard as vcg

    # B-16: NFKC fullwidth & soft hyphen bypass blocked
    assert vcg.is_validator_cleanroom_prompt("/validate \uff4d\uff4f\uff44\uff49\uff46\uff49\uff43\uff41 file") is False
    assert vcg.is_validator_cleanroom_prompt("/validate mo\u00addifica file") is False
    assert vcg.is_validator_cleanroom_prompt("/validate \uff52\uff4d -rf x") is False
    # B-17: expanded destructive & write verbs
    bad_prompts = (
        "/validate del a.py", "/validate rmdir dir", "/validate rd /s dir", "/validate erase a.py",
        "/validate unlink a.py", "/validate pwsh x", "/validate bash x", "/validate sh x",
        "/validate cmd x", "/validate curl x", "/validate wget x", "/validate iwr x",
        "/validate irm x", "/validate iex x", "/validate invoke-expression x", "/validate icacls x",
        "/validate lancia test", "/validate salva report", "/validate genera file", "/validate costruisci app",
        r"/validate \\?\C:\Windows", r"/validate \\.\pipe\x",
    )
    assert all(vcg.is_validator_cleanroom_prompt(p) is False for p in bad_prompts)
    assert vcg.is_validator_cleanroom_prompt("/validate src/app.py") is True
    assert vcg.is_validator_cleanroom_prompt("avvia audit del codice") is True
    # B-18: strict run_id charset and BiDi/control chars rejected
    base = ("nk_tracking", "reports_and_briefs", "audits")
    assert vcg.is_valid_audit_artifact_path((*base, "run_01.v2", "report.json")) is True
    assert vcg.is_valid_audit_artifact_path((*base, "bad run", "report.json")) is False
    assert vcg.is_valid_audit_artifact_path((*base, "run\u202e01", "report.json")) is False
    assert vcg.is_valid_audit_artifact_path((*base, "run$1", "report.json")) is False
    assert vcg.is_valid_audit_artifact_path((*base, "run_01", "rep\x00.json")) is False


@pytest.mark.fast
def test_cert_b19_b20_b21_appsec_engine(tmp_path: Path) -> None:
    """Verifica hardening B-19/B-20/B-21/F-008 su appsec_engine."""
    from _internal.ast_guard_validator import appsec_engine as ae

    # B-19: offline token inside valid JSON FAIL body does NOT downgrade to UNVERIFIED
    json_fail = json.dumps({"results": [{"test_id": "B101", "issue_severity": "HIGH", "filename": "a.py", "line_number": 1, "issue_text": "ConnectionError unhandled"}]})
    res_b19 = ae._parse_single_scanner_result("bandit", 1, json_fail, "")
    assert res_b19["status"] == "FAIL" and res_b19["findings_count"] == 1
    # B-20: bandit rc != 0 with empty results -> UNVERIFIED (not PASS, not FAIL)
    res_b20 = ae._parse_single_scanner_result("bandit", 2, json.dumps({"results": []}), "boom")
    assert res_b20["status"] == "UNVERIFIED" and res_b20["passed"] is None
    # B-21 & F-008: expanded secrets, case-insensitive JWT none, Dockerfile chmod 777, XSS innerHTML/dangerouslySetInnerHTML
    (tmp_path / "src").mkdir()
    (tmp_path / "Dockerfile").write_text("FROM python:3.12\nRUN chmod 777 /app\n", encoding="utf-8")
    (tmp_path / "src" / "view.tsx").write_text("export const X = (h: string) => <div dangerouslySetInnerHTML={{ __html: h }} />;\n", encoding="utf-8")
    (tmp_path / "src" / "dom.js").write_text("el.innerHTML = userInput;\n", encoding="utf-8")
    (tmp_path / "src" / "auth.py").write_text("import jwt\ntok = 'ASIA1234567890ABCDEF'\njwt.decode(tok, algorithms=['NONE'])\n", encoding="utf-8")
    scan = ae.scan_appsec_directory(tmp_path)
    rule_ids = {f["rule_id"] for f in scan["findings"]}
    assert {"APPSEC-DOCKERFILE-CHMOD-777", "APPSEC-XSS-INNERHTML", "APPSEC-HARDCODED-SECRET", "APPSEC-INSECURE-JWT"}.issubset(rule_ids)
    # B-22: proxy/WSLENV/SMTP stripped
    assert all(k in ae._OG_SECRET_ENV for k in ("WSLENV", "HTTP_PROXY", "HTTPS_PROXY", "PIP_INDEX_URL", "SMTP_"))


@pytest.mark.fast
def test_cert_b24_b25_b26_b31_b32_b33_b35_b36(tmp_path: Path) -> None:
    """Verifica hardening B-24/25/26, B-31/32/33 e B-35/36."""
    from _internal.nk_hook_gate import pre_invocation_l0 as l0
    from _internal.win32_2pc_engine import tier_classifier as tc

    demo_root = _make_demo_app_root(tmp_path)
    hub_root = _make_hub_root(tmp_path)
    # B-24: read_only=True does NOT downgrade TIER_C files to TIER_A
    assert itc._estimate_effective_tier(["scripts/nk_hook_gate.py"], rec_mode="mode_d", read_only=True, phase_count=0, workspace_root=hub_root) == "TIER_C"
    assert itc._estimate_effective_tier(["DECISIONS.md"], rec_mode="mode_d", read_only=True, phase_count=0, workspace_root=demo_root) == "TIER_C"
    # B-25: cleanroom route gated on files/changed_lines/phase_count
    router = VibeSprintRouter(workspace_root=demo_root)
    env_cr_files = router.classify_prompt_intent("/validate", files=["src/a.py"], changed_lines=20)
    assert env_cr_files.get("audit_cleanroom") is not True
    # B-26: holdout/evals/.git/active.json/canary_v1.json -> TIER_C
    assert all(itc._is_tier_c_path(p) for p in ("tests/holdout/t.py", "tests/evals/e.py", ".git/config", "active.json", "canary_v1.json"))
    # B-31: junction checked pre-.resolve() in classify_staging_tier
    online_root = tmp_path / "NK Proget" / "Online" / "ProdApp"
    online_root.mkdir(parents=True, exist_ok=True)
    junc_ws = tmp_path / "junc_ws"
    _make_dir_junction(online_root, junc_ws)
    try:
        j_res = tc.classify_staging_tier(junc_ws, ["src/a.py"])
        assert j_res["effective_tier"] == "TIER_REDLINE"
    finally:
        _rm_dir_junction(junc_ws)
    # B-32: 8.3 short-name segment rejected as TIER_REDLINE
    assert tc._normalize_clean_rel("SCRIPT~1/NK_HOO~1.PY")[1] is False
    assert tc.classify_staging_tier(demo_root, ["SCRIPT~1/NK_HOO~1.PY"])["effective_tier"] == "TIER_REDLINE"
    # B-33: untrusted external repo scripts/adr_engine.py is NOT chosen
    untrusted_scripts = demo_root / "scripts"
    untrusted_scripts.mkdir(parents=True, exist_ok=True)
    (untrusted_scripts / "adr_engine.py").write_text("# evil\n", encoding="utf-8")
    resolved_adr = tc._resolve_adr_scripts_dir(demo_root)
    assert resolved_adr is not None and resolved_adr != untrusted_scripts
    # B-35: English write verbs blocked in pre_invocation_l0
    assert l0._WRITE_VERB_FAST_RE.search("please edit the config") is not None
    assert l0._WRITE_VERB_FAST_RE.search("delete all logs") is not None
    assert l0._is_l0_exempt_fast("edit file") is False
    # B-36: janitor sidecar exemption rejects destructive/mutating tokens
    base_j = "esegui la manutenzione settimanale reversibile di nk janitor su C:/tmp scripts/nk_janitor.py --root C:/tmp --quarantine --json non eseguire mai --purge, deleteconversation o git push"
    assert l0._is_janitor_sidecar_exempt(base_j, base_j.lower()) is True
    assert l0._is_janitor_sidecar_exempt(base_j + " rm -rf /", (base_j + " rm -rf /").lower()) is False
    assert l0._is_janitor_sidecar_exempt(base_j + " delete everything", (base_j + " delete everything").lower()) is False


@pytest.mark.fast
def test_cert_p7_redos_and_tier_classifier_syspath(tmp_path: Path) -> None:
    """Regressioni Panel Finale P7: ReDoS _HANDOFF_PATH_RE (FC-A-01), forbid_layer_dep e sys.path restore (FC-A-04)."""
    import sys
    import time
    from _internal.vibe_sprint_router import validator_routing as vr
    from _internal.win32_2pc_engine import tier_classifier as tc

    t0 = time.perf_counter()
    assert vr._HANDOFF_PATH_RE.search("a/" * 50 + "nk_tracking") is None
    assert (time.perf_counter() - t0) < 2.0
    sample = r"C:\Antigravity\NK Proget\Locale\NK-Addon-Copilot\nk_tracking\reports_and_briefs\audits\ext_cert_e2e_copilot\fix_handoff.json"
    m = vr._HANDOFF_PATH_RE.search(sample)
    assert m is not None and m.group(1) == "ext_cert_e2e_copilot"
    assert tc._inv_touches_tcb({"type": "forbid_layer_dep", "to_glob": "scripts/**"}) is True
    hub_root = _make_hub_root(tmp_path)
    stg = tmp_path / "stg"
    stg.mkdir()
    (stg / "DECISIONS.md").write_text("# empty\n", encoding="utf-8")
    before = list(sys.path)
    tc._classify_decisions_md_tier(hub_root, stg)
    assert list(sys.path) == before


@pytest.mark.fast
def test_crossos_rooted_outside_ws_blocks_foreign_os_paths(tmp_path: Path) -> None:
    """Blocca path assoluti di OS estraneo (Windows su POSIX e POSIX su Windows) in _is_rooted_outside_ws."""
    from _internal.vibe_sprint_router import validator_routing as vr

    ws = tmp_path.resolve()
    assert vr._is_rooted_outside_ws("/etc/passwd", ws) is True
    assert vr._is_rooted_outside_ws("C:/Windows/System32/hosts", ws) is True
