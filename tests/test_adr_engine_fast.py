# -*- coding: utf-8 -*-
"""Domain suite: ADR MADR-Lite, hash-chain integrity, and AST invariants."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

import adr_engine
from _internal.adr_engine.chain_and_prompt import (
    compute_adr_event_sha256,
    parse_decisions_md,
    verify_decisions_chain,
)
from _internal.adr_engine.invariants import evaluate_adr_invariants


@pytest.mark.fast
def test_live_hub_decisions_chain_and_invariants() -> None:
    dec = HUB_ROOT / "DECISIONS.md"
    txt = dec.read_text(encoding="utf-8")
    entries = parse_decisions_md(txt)
    assert len(entries) >= 69
    assert "ADR-0069" in [e["adr_id"] for e in entries]
    assert int(entries[-1]["adr_id"].split("-")[1]) >= 69
    dag_pairs = {
        (inv["from_glob"], inv["to_module"])
        for ent in entries
        if ent["adr_id"] in ("ADR-0066", "ADR-0067")
        for inv in ent["invariants"]
        if inv.get("type") == "forbid_layer_dep"
        and str(inv.get("to_module", "")).startswith("_internal.")
    }
    assert len(dag_pairs) == 186
    chain = verify_decisions_chain(txt)
    assert chain["valid"] is True and chain["errors"] == []
    viols = evaluate_adr_invariants(HUB_ROOT)
    assert viols == []


@pytest.mark.fast
def test_adr_chain_detects_tampered_body() -> None:
    prev = "0" * 64
    invs = [{"type": "require_file", "path": "a.py"}]
    body = "Context: init. Opzioni: A/B. Decision: B. Conseguenze: ok. Revisit-If: never."
    sha = compute_adr_event_sha256(
        "ADR-0001", "Init", "ACCEPTED", "2026-12-22", [], invs, prev, body
    )
    good = (
        f"## ADR-0001: Init\n- status: ACCEPTED\n- date: 2026-12-22\n- supersedes: none\n"
        f"- invariants: {json.dumps(invs)}\n"
        f"- prev_event_sha256: {prev}\n- event_sha256: {sha}\n\n{body}\n"
    )
    assert verify_decisions_chain(good)["valid"] is True
    assert verify_decisions_chain(good.replace("Decision: B.", "Decision: A."))["valid"] is False


@pytest.mark.fast
def test_adr_invariants_require_and_forbid_file(tmp_path: Path) -> None:
    (tmp_path / "ok.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
    invs_ok = [
        {"type": "require_file", "path": "ok.py"},
        {"type": "require_symbol", "path": "ok.py", "symbol": "hello"},
        {"type": "forbid_path", "pattern": "forbidden.py"},
    ]
    prev = "0" * 64
    body = "Context: c. Opzioni: A/B. Decision: A. Conseguenze: ok. Revisit-If: never."
    sha = compute_adr_event_sha256(
        "ADR-0001", "T", "ACCEPTED", "2026-12-22", [], invs_ok, prev, body
    )
    (tmp_path / "DECISIONS.md").write_text(
        f"## ADR-0001: T\n- status: ACCEPTED\n- date: 2026-12-22\n- supersedes: none\n"
        f"- invariants: {json.dumps(invs_ok)}\n"
        f"- prev_event_sha256: {prev}\n- event_sha256: {sha}\n\n{body}\n",
        encoding="utf-8",
    )
    assert evaluate_adr_invariants(tmp_path) == []
    (tmp_path / "forbidden.py").write_text("BAD = 1\n", encoding="utf-8")
    assert len(evaluate_adr_invariants(tmp_path)) >= 1


@pytest.mark.fast
def test_adr_invariants_max_loc_and_import_cycle_negative(tmp_path: Path) -> None:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "big.py").write_text("x = 1\n" * 12, encoding="utf-8")
    (tmp_path / "scripts" / "mod_a.py").write_text("import mod_b\n", encoding="utf-8")
    (tmp_path / "scripts" / "mod_b.py").write_text("import mod_a\n", encoding="utf-8")
    invs = [
        {"type": "max_loc", "scope_glob": "scripts/big.py", "limit": 5},
        {"type": "forbid_import_cycle", "scope_glob": "scripts/mod_*.py"},
    ]
    prev = "0" * 64
    body = "Context: c. Opzioni: A/B. Decision: A. Conseguenze: fail. Revisit-If: never."
    sha = compute_adr_event_sha256(
        "ADR-0001", "Neg", "ACCEPTED", "2026-12-23", [], invs, prev, body
    )
    (tmp_path / "DECISIONS.md").write_text(
        f"## ADR-0001: Neg\n- status: ACCEPTED\n- date: 2026-12-23\n- supersedes: none\n"
        f"- invariants: {json.dumps(invs)}\n"
        f"- prev_event_sha256: {prev}\n- event_sha256: {sha}\n\n{body}\n",
        encoding="utf-8",
    )
    viols = evaluate_adr_invariants(tmp_path)
    msgs = " ".join(v["message"] for v in viols)
    assert "max_loc=5" in msgs and "ciclo import rilevato" in msgs


@pytest.mark.fast
def test_adr_superseding_disables_old_pin(tmp_path: Path) -> None:
    p0 = "0" * 64
    b1 = "Context: old. Opzioni: A/B. Decision: A. Conseguenze: pin. Revisit-If: never."
    i1 = [{"type": "require_file", "path": "gone.py"}]
    s1 = compute_adr_event_sha256("ADR-0001", "Old", "ACCEPTED", "2026-12-22", [], i1, p0, b1)
    b2 = "Context: new. Opzioni: A/B. Decision: B. Conseguenze: drop. Revisit-If: never."
    i2 = [{"type": "require_file", "path": "kept.py"}]
    s2 = compute_adr_event_sha256(
        "ADR-0002", "New", "ACCEPTED", "2026-12-22", ["ADR-0001"], i2, s1, b2
    )
    (tmp_path / "kept.py").write_text("K = 1\n", encoding="utf-8")
    (tmp_path / "DECISIONS.md").write_text(
        f"## ADR-0001: Old\n- status: ACCEPTED\n- date: 2026-12-22\n- supersedes: none\n"
        f"- invariants: {json.dumps(i1)}\n"
        f"- prev_event_sha256: {p0}\n- event_sha256: {s1}\n\n{b1}\n\n"
        f"## ADR-0002: New\n- status: ACCEPTED\n- date: 2026-12-22\n- supersedes: ADR-0001\n"
        f"- invariants: {json.dumps(i2)}\n"
        f"- prev_event_sha256: {s1}\n- event_sha256: {s2}\n\n{b2}\n",
        encoding="utf-8",
    )
    assert evaluate_adr_invariants(tmp_path) == []


@pytest.mark.fast
def test_adr_engine_cli_verify_json(capsys: pytest.CaptureFixture[str]) -> None:
    rc = adr_engine.main(["--verify", "--check-invariants", "--root", str(HUB_ROOT), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0 and payload["passed"] is True and payload["chain_valid"] is True


@pytest.mark.fast
def test_forbid_layer_dep_blocks_relative_and_scripts_prefix_imports() -> None:
    """Verify relative upward imports and scripts._internal.* cannot bypass forbid_layer_dep."""
    from _internal.adr_engine import invariants as inv

    py_rel = {
        "scripts/_internal/nk_common/bad_rel.py": "from ..win32_2pc_engine import constants\n",
        "scripts/_internal/nk_common/bad_pfx.py": (
            "from scripts._internal.win32_2pc_engine import constants\n"
        ),
        "scripts/_internal/nk_common/ok_mod.py": "from .io import atomic_write_bytes\n",
    }
    rule = {
        "from_glob": "scripts/_internal/nk_common/**",
        "to_module": "_internal.win32_2pc_engine",
    }
    viols = inv._check_forbid_layer_dep("ADR-0066", rule, py_rel, {})
    hit_files = {v["file_path"] for v in viols}
    assert hit_files == {
        "scripts/_internal/nk_common/bad_rel.py",
        "scripts/_internal/nk_common/bad_pfx.py",
    }

    tree, _ = inv._parse_py_entry("import os\n", "scripts/_internal/nk_common/ok.py", {})
    assert tree is not None
    first = inv._iter_tree_imports(tree, rel="scripts/_internal/nk_common/ok.py")
    first.clear()
    second = inv._iter_tree_imports(tree, rel="scripts/_internal/nk_common/ok.py")
    assert second == [(1, ["os"])]
    from _internal.nk_common import governance_token as gt, session_grant_store as sgs
    from _internal.win32_2pc_engine import governance_auth as ga

    assert hasattr(ga, "validate_override_reason")
    assert hasattr(sgs, "subprocess") and hasattr(sgs, "resolve_local_appdata_dir")
    for bad_ttl in (True, "bad"):
        with pytest.raises(gt.GovernanceTokenError):
            gt._coerce_positive_ttl(bad_ttl, gt.GovernanceTokenError)
