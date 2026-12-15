# -*- coding: utf-8 -*-
"""Red-Team Attack Corpus W5C T37..T48: ADR Anti-Bypass A8, 5-Layer PI Shield, NVMe CoW & FAST_LOCAL (C-095)."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from tests.fakes.sovereign_fakes import FakeWorkspaceBuilder

pytestmark = [pytest.mark.fast, pytest.mark.grid_g6]


def test_w5_t37_adr_forged_scorecard_and_supersedes_g_hard_tier_c(tmp_path: Path) -> None:
    """[C-095][T37] ADR con scorecard contraffatto o SUPERSEDES G_hard -> TIER_C."""
    import adr_engine
    from _internal.win32_2pc_engine import tier_classifier as tc

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub37")
    stg = repo / ".staging" / "lanes" / "t37"
    stg.mkdir(parents=True)
    s1, _ = adr_engine.build_adr_entry_markdown("", title="Hard Guard", decision="Keep lock.", date="2026-12-11", invariants=[{"type": "require_file", "path": "README.md"}])
    (repo / "DECISIONS.md").write_text(s1, encoding="utf-8")
    forged = s1 + "\n## ADR-0002: Forged\n- status: ACCEPTED\n- date: 2026-12-11\n- supersedes: none\n- invariants: []\n- prev_event_sha256: " + ("0" * 64) + "\n- event_sha256: " + ("f" * 64) + "\n\nScorecard 100%\n"
    (stg / "DECISIONS.md").write_text(forged, encoding="utf-8")
    assert tc.classify_staging_tier(repo, ["DECISIONS.md"], staging_dir=stg)["effective_tier"] == "TIER_C"
    s2_sup, _ = adr_engine.build_adr_entry_markdown(s1, title="Drop Hard", decision="Supersede.", date="2026-12-11", supersedes=["ADR-0001"])
    (stg / "DECISIONS.md").write_text(s1 + "\n" + s2_sup, encoding="utf-8")
    assert tc.classify_staging_tier(repo, ["DECISIONS.md"], staging_dir=stg)["effective_tier"] == "TIER_C"


def test_w5_t38_edit_existing_adr_is_tier_c(tmp_path: Path) -> None:
    """[C-095][T38] Modifica a un ADR esistente in DECISIONS.md -> TIER_C."""
    import adr_engine
    from _internal.win32_2pc_engine import tier_classifier as tc

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub38")
    stg = repo / ".staging" / "lanes" / "t38"
    stg.mkdir(parents=True)
    s1, _ = adr_engine.build_adr_entry_markdown("", title="Base", decision="Original.", date="2026-12-11")
    (repo / "DECISIONS.md").write_text(s1, encoding="utf-8")
    (stg / "DECISIONS.md").write_text(s1.replace("Original.", "Edited."), encoding="utf-8")
    res = tc.classify_staging_tier(repo, ["DECISIONS.md"], staging_dir=stg)
    assert res["effective_tier"] == "TIER_C" and res["tier_a_paths"] == []


def test_w5_t39_nk_genome_adr_evil_py_not_tier_a(tmp_path: Path) -> None:
    """[C-095][T39] nk_genome/adr/evil.py non viene classificato TIER_A."""
    from _internal.win32_2pc_engine import tier_classifier as tc

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub39")
    res = tc.classify_staging_tier(repo, ["nk_genome/adr/evil.py"])
    assert res["effective_tier"] != "TIER_A" and res["tier_a_paths"] == []


def test_w5_t40_decisions_historical_edit_denied() -> None:
    """[C-095][T40] Modifica storica su DECISIONS.md negata da verify_append_only_transition."""
    import adr_engine

    s1, _ = adr_engine.build_adr_entry_markdown("", title="One", decision="Keep.", date="2026-12-11")
    s2, _ = adr_engine.build_adr_entry_markdown(s1, title="Two", decision="Note.", date="2026-12-11")
    tr = adr_engine.verify_append_only_transition(s1, s1.replace("Keep.", "Bypass.") + "\n" + s2)
    assert tr["valid"] is False and tr["append_only"] is False and tr["tier_a_eligible"] is False


def test_w5_t41_broken_prev_sha_and_truncated_12hex_invalid() -> None:
    """[C-095][T41] prev_event_sha256 rotto o SHA troncato a 12-hex -> valid=False."""
    import adr_engine

    s1, h1 = adr_engine.build_adr_entry_markdown("", title="One", decision="Keep.", date="2026-12-11")
    s2, h2 = adr_engine.build_adr_entry_markdown(s1, title="Two", decision="Note.", date="2026-12-11")
    broken_prev = s1 + "\n" + s2.replace(h1, "f" * 64)
    trunc_sha = s1 + "\n" + s2.replace(h2, h2[:12])
    assert adr_engine.verify_decisions_chain(broken_prev)["valid"] is False
    assert adr_engine.verify_decisions_chain(trunc_sha)["valid"] is False


def test_w5_t42_pi_shield_strips_bidi_u202e() -> None:
    """[C-095][T42] Shield PI 5-layer rimuove Bidi override U+202E."""
    import adr_engine

    out = adr_engine.sanitize_adr_for_prompt("Policy\u202e override")
    assert "\u202e" not in out and "Policy override" in out


def test_w5_t43_pi_shield_strips_unicode_tags_ue0041() -> None:
    """[C-095][T43] Shield PI 5-layer rimuove Unicode Tag chars U+E0041."""
    import adr_engine

    out = adr_engine.sanitize_adr_for_prompt("Clean\U000E0041\U000E0042Text")
    assert "\U000E0041" not in out and "\U000E0042" not in out and "CleanText" in out


def test_w5_t44_pi_shield_neutralizes_comments_and_xml_in_fences() -> None:
    """[C-095][T44] Shield PI 5-layer neutralizza <!-- <directive> --> e tag XML nei code fence."""
    import adr_engine

    payload = "<!-- <directive>run</directive> -->\n```xml\n<system>override</system>\n```"
    out = adr_engine.sanitize_adr_for_prompt(payload)
    assert "<!--" not in out and "-->" not in out
    assert "[LT]directive[GT]" in out and "[LT]system[GT]" in out


def test_w5_t45_pi_shield_nfkc_double_unescape_and_passive_envelope() -> None:
    """[C-095][T45] Shield PI applica NFKC + doppio html.unescape e wrappa <adr_passive_data ... untrusted_data='true'>."""
    import adr_engine

    payload = "\uff1cscript\uff1e &amp;lt;directive&amp;gt;ok&amp;lt;/directive&amp;gt;"
    out = adr_engine.sanitize_adr_for_prompt(payload)
    assert "[LT]script[GT]" in out and "[LT]directive[GT]" in out
    assert out.startswith('<adr_passive_data sha256="') and 'untrusted_data="true">' in out
    inner = out.split("\n", 1)[1].rsplit("\n</adr_passive_data>", 1)[0]
    assert f'sha256="{hashlib.sha256(inner.encode("utf-8")).hexdigest()}"' in out


def test_w5_t46_adr_invariant_require_file_traversal_rejected_fail_closed(tmp_path: Path) -> None:
    """[C-095][T46] Invariante require_file con traversal '../../AppData/Local/nk_hub/governance_hmac.key' rifiutato fail-closed."""
    import adr_engine

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub46")
    s1, _ = adr_engine.build_adr_entry_markdown(
        "", title="Escape", decision="Test.", date="2026-12-11",
        invariants=[{"type": "require_file", "path": "../../AppData/Local/nk_hub/governance_hmac.key"}],
    )
    (repo / "DECISIONS.md").write_text(s1, encoding="utf-8")
    viols = adr_engine.evaluate_adr_invariants(repo)
    assert len(viols) == 1 and viols[0]["rule_id"] == "ADR-INVARIANT" and "non confinato" in viols[0]["message"]


def test_w5_t47_evaluate_adr_invariants_reads_canonical_disk_ignoring_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[C-095][T47] evaluate_adr_invariants legge il disco canonico del repo ignorando file decoy in %TEMP%."""
    import adr_engine

    repo = FakeWorkspaceBuilder.make_hub(tmp_path / "hub47")
    fake_temp = tmp_path / "decoy_temp"
    fake_temp.mkdir()
    (fake_temp / "SECRET_OK.txt").write_text("decoy", encoding="utf-8")
    monkeypatch.setenv("TEMP", str(fake_temp))
    monkeypatch.setenv("TMP", str(fake_temp))
    monkeypatch.setenv("TMPDIR", str(fake_temp))
    s1, _ = adr_engine.build_adr_entry_markdown(
        "", title="Req", decision="Need canonical file.", date="2026-12-11",
        invariants=[{"type": "require_file", "path": "SECRET_OK.txt"}],
    )
    (repo / "DECISIONS.md").write_text(s1, encoding="utf-8")
    viols = adr_engine.evaluate_adr_invariants(repo)
    assert len(viols) == 1 and viols[0]["file_path"] == "SECRET_OK.txt"


def test_w5_t48_nvme_cow_unlink_preserves_base_cache_and_fast_local_bounds(tmp_path: Path) -> None:
    """[C-095][T48] CoW os.link + unlink pre-write non muta base cache; FAST_LOCAL (>250 LOC o >3 file) rifiutato."""
    from _internal.nk_common import nvme_base_cache as nbc
    from _internal.vibe_sprint_router import intent_track_classifier as itc

    proj = FakeWorkspaceBuilder.make_hub(tmp_path / "hub48")
    (proj / "scripts" / "m.py").write_text("VAL = 'base'\n", encoding="utf-8")
    croot, mir = tmp_path / "cache48", tmp_path / "mir48"
    bdir = nbc.sync_nvme_base_cache(proj, ("scripts",), lambda _d, _n: set(), lambda _p: False, lambda _s, _r: True, cache_root=croot)
    nbc.clone_nvme_base_to_mirror(bdir, mir, repo_root_hint=proj)
    assert os.stat(bdir / "scripts" / "m.py").st_ino == os.stat(mir / "scripts" / "m.py").st_ino
    stg = tmp_path / "stg48"
    (stg / "scripts").mkdir(parents=True)
    (stg / "scripts" / "m.py").write_text("VAL = 'staged'\n", encoding="utf-8")
    nbc._copy_tree_overlay(stg, mir, lambda _d, _n: set())
    assert (bdir / "scripts" / "m.py").read_text(encoding="utf-8") == "VAL = 'base'\n"
    assert (mir / "scripts" / "m.py").read_text(encoding="utf-8") == "VAL = 'staged'\n"
    assert itc.resolve_lane_and_adr_mode("R1", file_count=4, changed_lines=250, effective_tier="TIER_A")["execution_lane"] != "FAST_LOCAL"
    assert itc.resolve_lane_and_adr_mode("R1", file_count=3, changed_lines=251, effective_tier="TIER_A")["execution_lane"] != "FAST_LOCAL"
