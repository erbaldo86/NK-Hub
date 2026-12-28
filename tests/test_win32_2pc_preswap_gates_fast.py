# -*- coding: utf-8 -*-
"""Domain suite: unconditional DECISIONS.md pre-swap gate and external TIER_C canary."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SCRIPTS_DIR = _REPO_ROOT / "scripts"
if _SCRIPTS_DIR.is_dir() and str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from _internal.adr_engine.chain_and_prompt import build_adr_entry_markdown
from _internal.win32_2pc_engine import canary_preswap, preswap_adr_gate, promoter as promoter_mod
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError
from _internal.win32_2pc_engine.preswap_adr_gate import (
    is_external_tier_c_batch,
    run_decisions_preswap_gate,
)
from _internal.win32_2pc_engine.promoter import promote_staging_to_production


def _append_adr(
    existing: str, *, title: str, decision: str, invariants: list[dict[str, Any]]
) -> str:
    section, _ = build_adr_entry_markdown(
        existing,
        title=title,
        decision=decision,
        status="ACCEPTED",
        invariants=invariants,
        date="2026-12-25",
    )
    prefix = existing.rstrip()
    return f"{prefix}\n\n{section}" if prefix else f"# Decisions\n\n{section}"


def _seed_repo(root: Path, *, external: bool, with_adr1: bool = True) -> str:
    base_doc = root / "docs" / "base.md"
    base_doc.parent.mkdir(parents=True, exist_ok=True)
    base_doc.write_text("# Base\n", encoding="utf-8")
    if external:
        (root / "src_app").mkdir(parents=True, exist_ok=True)
        (root / "nk_project.json").write_text(
            '{"schema_version": 1, "name": "demo_ext"}\n', encoding="utf-8"
        )
    if not with_adr1:
        return ""
    adr1 = _append_adr(
        "",
        title="Baseline doc invariant",
        decision="Keep docs/base.md present.",
        invariants=[{"type": "require_file", "path": "docs/base.md"}],
    )
    (root / "DECISIONS.md").write_text(adr1, encoding="utf-8")
    return adr1


def _stage_file(root: Path, rel: str, payload: bytes | str) -> Path:
    dest = root / ".staging" / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, bytes):
        dest.write_bytes(payload)
    else:
        dest.write_text(payload, encoding="utf-8")
    return dest


def _stage_deletions(root: Path, rels: list[str]) -> Path:
    return _stage_file(root, ".deleted_files.json", json.dumps(rels))


def _tamper_last_event_sha(text: str) -> str:
    marker = "- event_sha256: "
    idx = text.rfind(marker)
    val_idx = idx + len(marker)
    flipped = "0" if text[val_idx] != "0" else "1"
    return text[:val_idx] + flipped + text[val_idx + 1 :]


@pytest.mark.fast
def test_decisions_preswap_blocks_tampered_sha_hub_and_external(tmp_path: Path) -> None:
    for label, is_ext in (("hub", False), ("ext", True)):
        repo = tmp_path / f"tamper_{label}"
        adr1 = _seed_repo(repo, external=is_ext)
        inv = [{"type": "require_file", "path": "docs/base.md"}]
        adr2 = _append_adr(adr1, title="Second decision", decision="Add ADR.", invariants=inv)
        _stage_file(repo, "DECISIONS.md", _tamper_last_event_sha(adr2))
        with pytest.raises(TwoPhaseCommitError, match="ADR_PRESWAP_CHAIN_INVALID"):
            promote_staging_to_production(repo_root=repo, cleanup_staging=True)
        assert (repo / "DECISIONS.md").read_text(encoding="utf-8") == adr1


@pytest.mark.fast
def test_decisions_preswap_blocks_non_append_only_rewrite_and_truncation(tmp_path: Path) -> None:
    for label, is_ext in (("hub", False), ("ext", True)):
        repo = tmp_path / f"rewrite_{label}"
        adr1 = _seed_repo(repo, external=is_ext)
        inv = [{"type": "require_file", "path": "docs/base.md"}]
        rewritten = _append_adr("", title="Rewritten ADR", decision="Rewrites.", invariants=inv)
        _stage_file(repo, "DECISIONS.md", rewritten)
        with pytest.raises(TwoPhaseCommitError, match="ADR_PRESWAP_CHAIN_INVALID"):
            promote_staging_to_production(repo_root=repo, cleanup_staging=True)
        assert (repo / "DECISIONS.md").read_text(encoding="utf-8") == adr1

        _stage_file(repo, "DECISIONS.md", "")
        with pytest.raises(TwoPhaseCommitError, match="ADR_PRESWAP_CHAIN_INVALID"):
            promote_staging_to_production(repo_root=repo, cleanup_staging=True)
        assert (repo / "DECISIONS.md").read_text(encoding="utf-8") == adr1


@pytest.mark.fast
@pytest.mark.parametrize(
    ("case_name", "payload"),
    [("empty", b""), ("whitespace", b"   \n\t\n")],
)
@pytest.mark.parametrize("dry_run", [False, True])
def test_decisions_preswap_blocks_empty_or_whitespace_bootstrap(
    tmp_path: Path, case_name: str, payload: bytes, dry_run: bool
) -> None:
    for label, is_ext in (("hub", False), ("ext", True)):
        repo = tmp_path / f"boot_{case_name}_{int(dry_run)}_{label}"
        _seed_repo(repo, external=is_ext, with_adr1=False)
        assert not (repo / "DECISIONS.md").exists()
        _stage_file(repo, "DECISIONS.md", payload)
        with pytest.raises(TwoPhaseCommitError, match="ADR_PRESWAP_CHAIN_INVALID"):
            promote_staging_to_production(repo_root=repo, cleanup_staging=True, dry_run=dry_run)
        assert not (repo / "DECISIONS.md").exists()


@pytest.mark.fast
def test_decisions_preswap_blocks_unsatisfied_invariants_and_forbid_path(tmp_path: Path) -> None:
    for label, is_ext in (("hub", False), ("ext", True)):
        repo = tmp_path / f"inv_{label}"
        adr1 = _seed_repo(repo, external=is_ext)
        miss_inv = [{"type": "require_file", "path": "docs/missing.md"}]
        missing_adr = _append_adr(adr1, title="Need file", decision="Missing.", invariants=miss_inv)
        _stage_file(repo, "DECISIONS.md", missing_adr)
        with pytest.raises(TwoPhaseCommitError, match="ADR_PRESWAP_INVARIANTS_FAILED"):
            promote_staging_to_production(repo_root=repo, cleanup_staging=True)
        assert (repo / "DECISIONS.md").read_text(encoding="utf-8") == adr1

        (repo / "docs" / "banned.txt").write_text("forbidden\n", encoding="utf-8")
        ban_inv = [{"type": "forbid_path", "pattern": "docs/banned.txt"}]
        forbid_adr = _append_adr(adr1, title="No banned", decision="Banned.", invariants=ban_inv)
        _stage_file(repo, "DECISIONS.md", forbid_adr)
        with pytest.raises(TwoPhaseCommitError, match="ADR_PRESWAP_INVARIANTS_FAILED"):
            promote_staging_to_production(repo_root=repo, cleanup_staging=True)
        assert (repo / "DECISIONS.md").read_text(encoding="utf-8") == adr1


@pytest.mark.fast
def test_decisions_preswap_blocks_delete_and_invalid_utf8(tmp_path: Path) -> None:
    for label, is_ext in (("hub", False), ("ext", True)):
        repo = tmp_path / f"del_{label}"
        adr1 = _seed_repo(repo, external=is_ext)
        _stage_deletions(repo, ["DECISIONS.md"])
        with pytest.raises(TwoPhaseCommitError, match="ADR_PRESWAP_DELETE_BLOCKED"):
            promote_staging_to_production(repo_root=repo, cleanup_staging=True)
        assert (repo / "DECISIONS.md").read_text(encoding="utf-8") == adr1

    utf_repo = tmp_path / "utf_bad"
    adr1 = _seed_repo(utf_repo, external=False)
    for bad_bytes in (b"\xff\xfe\x80", "bad \ufffd char\n".encode("utf-8"), b"bad\x00byte\n"):
        _stage_file(utf_repo, "DECISIONS.md", bad_bytes)
        with pytest.raises(TwoPhaseCommitError, match="ADR_PRESWAP_INVALID_UTF8"):
            promote_staging_to_production(repo_root=utf_repo, cleanup_staging=True)
        assert (utf_repo / "DECISIONS.md").read_text(encoding="utf-8") == adr1


@pytest.mark.fast
def test_decisions_preswap_blocks_simultaneous_promote_and_delete(tmp_path: Path) -> None:
    for label, is_ext in (("hub", False), ("ext", True)):
        repo = tmp_path / f"prom_del_{label}"
        adr1 = _seed_repo(repo, external=is_ext)
        adr2 = _append_adr(
            adr1,
            title="Simultaneous promote and delete",
            decision="Valid ADR paired with a deletion request must fail closed.",
            invariants=[{"type": "require_file", "path": "docs/base.md"}],
        )
        _stage_file(repo, "DECISIONS.md", adr2)
        _stage_deletions(repo, ["DECISIONS.md"])
        for dry_run in (True, False):
            with pytest.raises(TwoPhaseCommitError, match="ADR_PRESWAP_DELETE_BLOCKED"):
                promote_staging_to_production(repo_root=repo, cleanup_staging=True, dry_run=dry_run)
            assert (repo / "DECISIONS.md").read_text(encoding="utf-8") == adr1


@pytest.mark.fast
def test_decisions_preswap_valid_coswap_and_dry_run_parity(tmp_path: Path) -> None:
    for label, is_ext in (("hub", False), ("ext", True)):
        repo = tmp_path / f"ok_{label}"
        adr1 = _seed_repo(repo, external=is_ext)
        adr2 = _append_adr(
            adr1,
            title="Require co-swapped spec",
            decision="Promote docs/spec.md together with ADR-0002.",
            invariants=[{"type": "require_file", "path": "docs/spec.md"}],
        )
        _stage_file(repo, "DECISIONS.md", _tamper_last_event_sha(adr2))
        with pytest.raises(TwoPhaseCommitError, match="ADR_PRESWAP_CHAIN_INVALID"):
            promote_staging_to_production(repo_root=repo, dry_run=True)

        _stage_file(repo, "DECISIONS.md", adr2)
        _stage_file(repo, "docs/spec.md", "# Spec\n")
        dry_res = promote_staging_to_production(repo_root=repo, dry_run=True)
        assert dry_res["status"] == "DRY_RUN_OK"
        assert not (repo / "docs" / "spec.md").exists()

        res = promote_staging_to_production(repo_root=repo, cleanup_staging=True)
        assert res["status"] == "SUCCESS"
        assert "ADR-0002" in (repo / "DECISIONS.md").read_text(encoding="utf-8")
        assert (repo / "docs" / "spec.md").read_text(encoding="utf-8") == "# Spec\n"


@pytest.mark.fast
def test_decisions_preswap_reparse_prod_error_and_unsafe_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "edge_repo"
    adr1 = _seed_repo(repo, external=False)
    adr2 = _append_adr(
        adr1,
        title="Edge ADR",
        decision="Edge checks.",
        invariants=[{"type": "require_file", "path": "docs/base.md"}],
    )
    run_decisions_preswap_gate(repo, [(None, Path("docs/other.md"), None, b"ok\n", "0" * 64)], ())

    dec_entry = (None, Path("DECISIONS.md"), None, adr2.encode("utf-8"), "0" * 64)
    with monkeypatch.context() as mp:
        mp.setattr(preswap_adr_gate, "_is_reparse_point", lambda p: Path(p).name == "DECISIONS.md")
        with pytest.raises(TwoPhaseCommitError, match="ADR_PRESWAP_REPARSE_BLOCKED"):
            run_decisions_preswap_gate(repo, [dec_entry], ())

    for bad_rel in ("../escape.txt", "/abs.txt", "ads:stream.txt"):
        bad_entry = (None, bad_rel, None, b"x\n", "0" * 64)
        with pytest.raises(TwoPhaseCommitError, match="ADR_PRESWAP_UNSAFE_PATH"):
            run_decisions_preswap_gate(repo, [dec_entry, bad_entry], ())

    (repo / "DECISIONS.md").write_bytes(b"\xff\xfe\x80")
    with pytest.raises(TwoPhaseCommitError, match="ADR_PRESWAP_PROD_READ_FAILED"):
        run_decisions_preswap_gate(repo, [dec_entry], ())


@pytest.mark.fast
def test_external_app_tier_c_blocks_invalid_files_unattested(tmp_path: Path) -> None:
    cases = (
        ("Dockerfile", "RUN echo missing_from\n"),
        ("pyproject.toml", "[broken_toml\n"),
        ("prisma/schema.prisma", "model User { id Int\n"),
        ("src_app/auth/login.py", "def broken(:\n"),
    )
    for idx, (rel_path, bad_content) in enumerate(cases):
        repo = tmp_path / f"ext_bad_{idx}"
        _seed_repo(repo, external=True, with_adr1=False)
        _stage_file(repo, rel_path, bad_content)
        with pytest.raises(TwoPhaseCommitError, match="External Tier-C Canary"):
            promote_staging_to_production(repo_root=repo, cleanup_staging=True)
        assert not (repo / rel_path).exists()


@pytest.mark.fast
def test_external_app_tier_c_spy_unattested_and_tier_a_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "ext_spy"
    _seed_repo(repo, external=True, with_adr1=False)
    real_canary = canary_preswap.run_external_tier_c_preswap_canary
    calls: list[str] = []

    def _spy(root: Path, to_promote: Any, validated_deletions: Any = ()) -> None:
        calls.append(str(to_promote[0][1]).replace("\\", "/"))
        real_canary(root, to_promote, validated_deletions)

    with monkeypatch.context() as mp:
        mp.setattr(promoter_mod, "run_external_tier_c_preswap_canary", _spy)
        _stage_file(repo, "Dockerfile", "FROM python:3.12-slim\n")
        res1 = promote_staging_to_production(repo_root=repo, cleanup_staging=True)
        assert res1["status"] == "SUCCESS"
        assert calls == ["Dockerfile"]

    calls.clear()
    with monkeypatch.context() as mp:
        mp.setattr(canary_preswap, "run_external_tier_c_preswap_canary", _spy)
        _stage_file(repo, "Dockerfile", "FROM python:3.13-slim\n")
        res2 = promote_staging_to_production(repo_root=repo, cleanup_staging=True)
        assert res2["status"] == "SUCCESS"
        assert calls == ["Dockerfile"]

        calls.clear()
        _stage_file(repo, "src_app/hello.py", "ANSWER = 42\n")
        res3 = promote_staging_to_production(repo_root=repo, cleanup_staging=True)
        assert res3["status"] == "SUCCESS"
        assert calls == []
        assert (repo / "src_app" / "hello.py").read_text(encoding="utf-8") == "ANSWER = 42\n"


@pytest.mark.fast
def test_external_app_attested_tier_c_calls_canary_once_and_detector(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ext_repo = tmp_path / "ext_once"
    _seed_repo(ext_repo, external=True, with_adr1=False)
    hub_repo = tmp_path / "hub_det"
    _seed_repo(hub_repo, external=False, with_adr1=False)
    (hub_repo / ".agents" / "skills").mkdir(parents=True, exist_ok=True)
    (hub_repo / "scripts").mkdir(parents=True, exist_ok=True)
    (hub_repo / "scripts" / "tensor_rsi.py").write_text("", encoding="utf-8")

    df_bytes = b"FROM python:3.12-slim\n"
    stg_df = _stage_file(ext_repo, "Dockerfile", df_bytes)
    to_promote = [(stg_df, Path("Dockerfile"), ext_repo / "Dockerfile", df_bytes, "0" * 64)]
    batch_targets = [("Dockerfile", ext_repo / "Dockerfile")]

    assert is_external_tier_c_batch(ext_repo, []) is False
    assert is_external_tier_c_batch(hub_repo, batch_targets) is False
    assert is_external_tier_c_batch(ext_repo, batch_targets, staging_dir=ext_repo / ".staging")

    calls: list[int] = []
    with monkeypatch.context() as mp:
        mp.setattr(
            canary_preswap,
            "run_external_tier_c_preswap_canary",
            lambda _r, _t, _d=(): calls.append(1),
        )
        promoter_mod._verify_preswap_locks_and_canary(
            ext_repo,
            batch_targets,
            post_commit_consolidate=False,
            has_valid_gov_token=False,
            attested_tier_b=False,
            dry_run=False,
            to_promote=to_promote,
            validated_deletions=(),
            staging_dir=ext_repo / ".staging",
            attested_tier_c=True,
        )
    assert calls == [1]

    del_calls: list[list[str]] = []
    auth_file = ext_repo / "src_app" / "auth" / "old.py"
    auth_file.parent.mkdir(parents=True, exist_ok=True)
    auth_file.write_text("X = 1\n", encoding="utf-8")
    _stage_deletions(ext_repo, ["src_app/auth/old.py"])
    with monkeypatch.context() as mp:
        mp.setattr(
            canary_preswap,
            "run_external_tier_c_preswap_canary",
            lambda _r, _t, vd=(): del_calls.append([str(d[0]) for d in vd]),
        )
        del_res = promote_staging_to_production(repo_root=ext_repo, cleanup_staging=True)
    assert del_res["status"] == "SUCCESS"
    assert del_calls == [["src_app/auth/old.py"]]
    assert not auth_file.exists()


@pytest.mark.integration
def test_preswap_adr_gate_and_promoter_isolated_stdlib_import() -> None:
    gate_scripts = Path(preswap_adr_gate.__file__).resolve().parents[2]
    prod_scripts = Path(canary_preswap.__file__).resolve().parents[2]
    overlay_line = (
        ""
        if gate_scripts == prod_scripts
        else (
            "import _internal.win32_2pc_engine as _pkg; "
            f"_pkg.__path__.insert(0, {str(gate_scripts / '_internal' / 'win32_2pc_engine')!r}); "
        )
    )
    smoke_code = (
        f"import sys; sys.path.insert(0, {str(prod_scripts)!r}); {overlay_line}"
        "import _internal.win32_2pc_engine.preswap_adr_gate as g; "
        "import _internal.win32_2pc_engine.promoter as p; "
        "assert hasattr(p, 'run_decisions_preswap_gate'); "
        "assert hasattr(p, 'is_external_tier_c_batch'); "
        "assert callable(g.run_decisions_preswap_gate) and 'pydantic' not in sys.modules; "
        "print('STDLIB_PRESWAP_OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-u", "-c", smoke_code],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0 and "STDLIB_PRESWAP_OK" in proc.stdout, proc.stderr


@pytest.mark.fast
def test_p0_2_arch_baseline_unblocked_on_external_app_and_locked_on_hub(tmp_path: Path) -> None:
    """Fix P0-2: arch_baseline.json excluded from _COMMON_GOV_DENYLIST, kept on Hub & TIER_C."""
    from _internal.win32_2pc_engine import constants as c_mod, external_tier_rules as ext_rules
    from _internal.win32_2pc_engine.tier_classifier import classify_staging_tier

    assert "nk_tracking/arch_baseline.json" not in c_mod._COMMON_GOV_DENYLIST
    assert "arch_baseline.json" not in c_mod._COMMON_GOV_DENYLIST
    assert "nk_tracking/arch_baseline.json" in c_mod.PROTECTED_GOVERNANCE_DENYLIST
    assert "arch_baseline.json" in c_mod.PROTECTED_GOVERNANCE_DENYLIST
    assert "nk_tracking/arch_baseline.json" in ext_rules._EXT_TIER_C_EXACT
    assert "arch_baseline.json" in ext_rules._EXT_TIER_C_EXACT

    ext_repo = tmp_path / "ext_app_gov"
    _seed_repo(ext_repo, external=True, with_adr1=False)
    assert c_mod.is_protected_governance_path("nk_tracking/arch_baseline.json", ext_repo) is False
    assert c_mod.is_protected_governance_path("arch_baseline.json", ext_repo) is False
    assert c_mod.is_protected_governance_path("nk_tracking/arch_baseline.json", _REPO_ROOT) is True
    assert c_mod.is_protected_governance_path("arch_baseline.json", _REPO_ROOT) is True

    cls_res = classify_staging_tier(ext_repo, ["nk_tracking/arch_baseline.json"])
    assert cls_res["repo_role"] == "EXTERNAL_APP"
    assert cls_res["effective_tier"] == "TIER_C"


@pytest.mark.fast
def test_p0_2_external_app_sublane_coswap_arch_baseline_and_oracle_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fix P0-2: lock_refreeze + sublane_consolidator allow arch_baseline + oracle_lock co-swap."""
    from _internal.nk_common.oracle_lock import compute_combined_sha256, compute_lf_sha256
    from _internal.win32_2pc_engine import lock_refreeze as lr, sublane_consolidator as sc

    ext_repo = tmp_path / "ext_app_coswap"
    _seed_repo(ext_repo, external=True, with_adr1=False)
    lr.assert_refreeze_authorized(
        ext_repo,
        ["nk_tracking/arch_baseline.json", "tests/test_app_unit.py"],
        has_valid_gov_token=False,
    )
    with pytest.raises(TwoPhaseCommitError, match="GOVERNANCE_LOCK_REFREEZE_DENIED"):
        lr.assert_refreeze_authorized(
            _REPO_ROOT,
            ["nk_tracking/arch_baseline.json"],
            has_valid_gov_token=False,
        )

    (ext_repo / "tests").mkdir(parents=True, exist_ok=True)
    t_init = ext_repo / "tests" / "test_app_unit.py"
    t_init.write_text("def test_one():\n    assert 1 == 1\n", encoding="utf-8")
    (ext_repo / "nk_tracking").mkdir(parents=True, exist_ok=True)
    fmap = {"test_app_unit.py": compute_lf_sha256(t_init)}
    ol_path = ext_repo / "nk_tracking" / "oracle_lock.json"
    ol_path.write_text(
        json.dumps(
            {
                "schema_version": "oracle-manifest-v1",
                "target": "../tests",
                "files": fmap,
                "combined_sha256": compute_combined_sha256(fmap),
            }
        ),
        encoding="utf-8",
    )

    canary_hits: list[list[str]] = []
    monkeypatch.setattr(
        promoter_mod,
        "run_external_tier_c_preswap_canary",
        lambda _r, to_p, _vd=(): canary_hits.append([str(e[1]).replace("\\", "/") for e in to_p]),
    )

    sub_a = ext_repo / ".staging" / "lanes" / "wave_a"
    sub_b = ext_repo / ".staging" / "lanes" / "wave_b"
    (sub_a / "nk_tracking").mkdir(parents=True, exist_ok=True)
    (sub_b / "tests").mkdir(parents=True, exist_ok=True)
    new_bl = {"policy": "NK-DeepModule-v1", "files": {}}
    (sub_a / "nk_tracking" / "arch_baseline.json").write_text(
        json.dumps(new_bl, indent=2) + "\n", encoding="utf-8"
    )
    new_test_src = "def test_one():\n    assert 2 == 2\n"
    (sub_b / "tests" / "test_app_unit.py").write_text(new_test_src, encoding="utf-8")

    con_res = sc.consolidate_sublanes_and_promote(
        ext_repo,
        "wave",
        use_commit_train=False,
        allow_governance_override=False,
        run_combined_gate_fn=lambda _dir, _lane: {"passed": True},
    )
    assert con_res["passed"] is True
    assert con_res["status"] == "CONSOLIDATED_PROMOTED"
    assert any("nk_tracking/arch_baseline.json" in batch for batch in canary_hits)
    assert (
        json.loads((ext_repo / "nk_tracking" / "arch_baseline.json").read_text("utf-8")) == new_bl
    )
    assert (ext_repo / "tests" / "test_app_unit.py").read_text("utf-8") == new_test_src

    # Verify atomic oracle_lock.json co-swap together with arch_baseline.json on EXTERNAL_APP.
    (ext_repo / "tests" / "test_app_unit.py").write_text(
        "def test_one():\n    assert 1 == 1\n", encoding="utf-8"
    )
    coswap_lane = ext_repo / ".staging" / "lanes" / "coswap_ol"
    (coswap_lane / "nk_tracking").mkdir(parents=True, exist_ok=True)
    (coswap_lane / "tests").mkdir(parents=True, exist_ok=True)
    updated_bl = {"policy": "NK-DeepModule-v1", "files": {"src_app/a.py": {"lines": 10}}}
    (coswap_lane / "nk_tracking" / "arch_baseline.json").write_text(
        json.dumps(updated_bl, indent=2) + "\n", encoding="utf-8"
    )
    v3_test = "def test_one():\n    assert 3 == 3\n"
    (coswap_lane / "tests" / "test_app_unit.py").write_text(v3_test, encoding="utf-8")
    promo_res = promote_staging_to_production(
        repo_root=ext_repo,
        lane_id="coswap_ol",
        post_commit_consolidate=True,
        allow_governance_override=False,
        cleanup_staging=True,
    )
    assert promo_res["status"] == "SUCCESS"
    assert "oracle_lock.json" in promo_res.get("refrozen_locks", [])
    assert json.loads(ol_path.read_text("utf-8"))["files"]["test_app_unit.py"] == compute_lf_sha256(
        t_init
    )


@pytest.mark.fast
def test_fix3_strip_win_nt_prefix_and_mutex_hash_parity(tmp_path: Path) -> None:
    import os

    from _internal.nk_common.nvme_storage_guards import _strip_win_nt_prefix, repo_path_hash12

    assert _strip_win_nt_prefix(r"\\?\C:\Antigravity\NK_Hub") == r"C:\Antigravity\NK_Hub"
    assert _strip_win_nt_prefix("//?/C:/Antigravity/NK_Hub") == r"C:\Antigravity\NK_Hub"
    assert _strip_win_nt_prefix(r"\\?\UNC\srv\share\repo") == r"\\srv\share\repo"
    assert _strip_win_nt_prefix(r"\??\C:\Antigravity\NK_Hub") == r"C:\Antigravity\NK_Hub"
    assert _strip_win_nt_prefix(r"C:\Antigravity\NK_Hub") == r"C:\Antigravity\NK_Hub"
    assert _strip_win_nt_prefix(r"\\.\pipe\nk_test") == r"\\.\pipe\nk_test"

    if os.name == "nt":
        plain = str(tmp_path.resolve())
        ext = f"\\\\?\\{plain}"
        assert repo_path_hash12(ext) == repo_path_hash12(plain)


@pytest.mark.fast
def test_external_tier_c_dry_run_rejects_raw_ufffd_and_null_allows_escape(
    tmp_path: Path,
) -> None:
    """Verify --promote-staging --dry-run runs fast syntax/UTF-8 check on external Tier-C."""
    from conftest import call_script_main_captured, load_nk_script_module

    win32_2pc_mod = load_nk_script_module("win32_2pc_engine")
    repo = tmp_path / "ext_dry_run_utf8"
    _seed_repo(repo, external=True, with_adr1=False)
    (repo / "tests").mkdir(parents=True, exist_ok=True)
    (repo / "tests" / "test_smoke.py").write_text("def test_ok():\n    assert True\n", "utf-8")
    (repo / "tsconfig.json").write_text('{"compilerOptions": {}}\n', encoding="utf-8")
    cli_args = ["--promote-staging", "--dry-run", "--repo-root", str(repo)]
    rel_target = "src_app/auth/login.py"

    for bad_payload in (
        b'TOKEN_ERR = "bad \xef\xbf\xbd char"\n',
        b'TOKEN_ERR = "bad \x00 byte"\n',
        b"def broken(:\n",
    ):
        _stage_file(repo, rel_target, bad_payload)
        rc, out, err = call_script_main_captured(win32_2pc_mod, cli_args)
        assert rc == 1, f"Expected dry-run rejection, got rc={rc}, out={out!r}, err={err!r}"
        assert "External Tier-C Canary" in err
        assert not (repo / rel_target).exists()

    _stage_file(repo, rel_target, b'TOKEN_OK = "safe \\ufffd escape"\n')
    rc_ok, out_ok, err_ok = call_script_main_captured(win32_2pc_mod, cli_args)
    assert rc_ok == 0, f"Expected DRY_RUN_OK, got rc={rc_ok}, out={out_ok!r}, err={err_ok!r}"
    parsed = json.loads(out_ok)
    assert parsed["status"] == "DRY_RUN_OK"
    assert parsed["passed"] is True
    assert parsed["dry_run"] is True
    assert not (repo / rel_target).exists()


@pytest.mark.fast
def test_external_tier_c_dry_run_skips_when_attested_or_tier_a_or_subprocesses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify dry_run skips slow external smokes and guards attested/Tier-A branches."""
    repo = tmp_path / "ext_dry_run_guards"
    _seed_repo(repo, external=True, with_adr1=False)
    (repo / "tests").mkdir(parents=True, exist_ok=True)
    (repo / "tests" / "test_smoke.py").write_text("def test_ok():\n    assert True\n", "utf-8")
    (repo / "tsconfig.json").write_text('{"compilerOptions": {}}\n', encoding="utf-8")

    def _forbid_full_canary(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("Slow full external canary must not run during dry_run")

    monkeypatch.setattr(canary_preswap, "run_external_tier_c_preswap_canary", _forbid_full_canary)
    monkeypatch.setattr(promoter_mod, "run_external_tier_c_preswap_canary", _forbid_full_canary)
    monkeypatch.setattr(canary_preswap, "_run_ext_mirror_smokes", _forbid_full_canary)

    _stage_file(repo, "Dockerfile", b"FROM python:3.12-slim\n")
    _stage_file(repo, "src_app/auth/token.py", b'SAFE = "\\ufffd"\n')
    res_ok = promote_staging_to_production(repo_root=repo, dry_run=True)
    assert res_ok["status"] == "DRY_RUN_OK"

    bad_entry = (
        repo / ".staging" / "src_app" / "auth" / "token.py",
        Path("src_app/auth/token.py"),
        repo / "src_app" / "auth" / "token.py",
        b'BAD = "\xef\xbf\xbd"\n',
        "0" * 64,
    )
    promoter_mod._verify_preswap_locks_and_canary(
        repo,
        [("src_app/auth/token.py", repo / "src_app" / "auth" / "token.py")],
        post_commit_consolidate=False,
        has_valid_gov_token=False,
        attested_tier_b=False,
        dry_run=True,
        to_promote=[bad_entry],
        validated_deletions=(),
        staging_dir=repo / ".staging",
        attested_tier_c=True,
    )

    tier_a_repo = tmp_path / "ext_dry_run_tier_a"
    _seed_repo(tier_a_repo, external=True, with_adr1=False)
    _stage_file(tier_a_repo, "src_app/hello.py", b'OK = "\\ufffd"\n')
    res_tier_a = promote_staging_to_production(repo_root=tier_a_repo, dry_run=True)
    assert res_tier_a["status"] == "DRY_RUN_OK"
