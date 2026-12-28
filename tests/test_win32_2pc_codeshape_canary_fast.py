# -*- coding: utf-8 -*-
"""Domain suite: Win32 2PC code-shape pre-swap ratchet, tier-C TCB locks, and hooks canary."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))

from _internal.nk_common.governance_seal import (
    GOV_LOCK_EXTRA_REPO_FILES,
    collect_extra_governance_tcb_hashes,
)
from _internal.nk_common.oracle_lock import compute_lf_sha256
from _internal.win32_2pc_engine import canary_preswap, lock_refreeze as lr, promoter as promoter_mod
from _internal.win32_2pc_engine.constants import TwoPhaseCommitError, is_protected_governance_path
from _internal.win32_2pc_engine.hooks_canary_validator import (
    _assert_hooks_json_preserves_pretooluse,
)
from _internal.win32_2pc_engine.promoter import promote_staging_to_production
from _internal.win32_2pc_engine.tier_classifier import (
    TIER_C_EXACT,
    TIER_C_PREFIXES,
    _TIER_B_PREFIXES,
    classify_staging_tier,
)

_POLICY_REL = "nk_genome/configs/code_shape_policy.json"
_BASELINE_REL = "nk_tracking/arch_baseline.json"
_ERR_REG = "CODE_SHAPE_RATCHET_REGRESSION"
_ERR_JSON = "CODE_SHAPE_RATCHET_INVALID_JSON"


def _staged_entry(
    root: Path, rel_posix: str, raw_bytes: bytes
) -> tuple[Path, Path, Path, bytes, str]:
    rel_path = Path(rel_posix)
    return (root / ".staging" / rel_path, rel_path, root / rel_path, raw_bytes, "0" * 64)


def _run_ratchet(root: Path, specs: list[tuple[str, bytes]], deletions: tuple | list = ()) -> None:
    entries = [_staged_entry(root, rel_posix, raw_bytes) for rel_posix, raw_bytes in specs]
    canary_preswap.run_code_shape_preswap_ratchet(root, entries, validated_deletions=deletions)


def _write_policy_file(root: Path, payload: dict | None = None) -> Path:
    policy_path = root / _POLICY_REL
    policy_path.parent.mkdir(parents=True, exist_ok=True)
    data = (
        payload if payload is not None else {"schema_version": "nk-code-shape-v3.1", "profiles": {}}
    )
    policy_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return policy_path


def _build_procedural_lines(line_count: int) -> bytes:
    header = "def run_step(item: int) -> int:\n    print(item)\n    return item\n"
    return (header + "VALUE = 1\n" * max(1, line_count - 3)).encode("utf-8")


def _build_high_cogc_source(extra_branches: int = 0) -> bytes:
    base = (
        "def heavy_brancher(values: list[int]) -> int:\n    total = 0\n    for item in values:\n"
        "        if item > 0:\n            if item % 2 == 0:\n                if item > 10:\n"
        "                    total += item\n"
        "            elif item > 5:\n                total += 1\n"
        "        if item < 0:\n            if item < -10:\n                total -= item\n"
    )
    extra = "".join(
        f"        if item == {offset + 100}:\n            total += 1\n"
        for offset in range(extra_branches)
    )
    return (base + extra + "    return total\n").encode("utf-8")


@pytest.mark.fast
def test_hooks_canary_allows_write_only_pretooluse() -> None:
    raw = (HUB_ROOT / ".agents/plugins/nk-gate/hooks.json").read_bytes()
    _assert_hooks_json_preserves_pretooluse(
        [(None, ".agents/plugins/nk-gate/hooks.json", None, raw)], ()
    )


@pytest.mark.fast
def test_deleted_files_json_not_in_tier_c() -> None:
    assert ".deleted_files.json" not in TIER_C_EXACT


@pytest.mark.fast
def test_governance_seal_extra_files_covers_agents_and_codeshape_ssot() -> None:
    assert len(GOV_LOCK_EXTRA_REPO_FILES) == 33
    assert len(set(GOV_LOCK_EXTRA_REPO_FILES)) == 33
    agents_dir = HUB_ROOT / ".agents"
    expected_agents = {
        f"../{fp.relative_to(HUB_ROOT).as_posix()}"
        for fp in agents_dir.rglob("*")
        if fp.is_file() and "__pycache__" not in fp.parts
    }
    assert expected_agents
    assert sorted(expected_agents - set(GOV_LOCK_EXTRA_REPO_FILES)) == []
    for rel in (
        "../nk_genome/configs/code_shape_policy.json",
        "../nk_genome/configs/presets/ruff_nk_v3.toml",
        "../ruff.toml",
        "../.agents/rules/code_shape_and_hygiene.md",
    ):
        assert rel in GOV_LOCK_EXTRA_REPO_FILES


@pytest.mark.fast
def test_governance_lock_seals_all_existing_extra_repo_files() -> None:
    gov_lock = HUB_ROOT / "nk_tracking" / "governance_lock.json"
    seal_fp = HUB_ROOT / "scripts" / "_internal" / "nk_common" / "governance_seal.py"
    expected_on_disk = [
        rel for rel in GOV_LOCK_EXTRA_REPO_FILES if (HUB_ROOT / "scripts" / rel).resolve().is_file()
    ]
    assert len(expected_on_disk) == 33
    assert (
        lr._extract_gov_extra_files_from_source(seal_fp.read_bytes()) == GOV_LOCK_EXTRA_REPO_FILES
    )
    if gov_lock.is_file():
        locked_files = json.loads(gov_lock.read_text(encoding="utf-8-sig"))["files"]
        if locked_files.get("_internal/nk_common/governance_seal.py") == compute_lf_sha256(seal_fp):
            assert [rel for rel in expected_on_disk if rel not in locked_files] == []
            return
    collected = collect_extra_governance_tcb_hashes(HUB_ROOT)
    assert sorted(collected) == sorted(expected_on_disk)
    assert "../ruff.toml" in collected and "../.agents/rules/code_shape_and_hygiene.md" in collected


@pytest.mark.fast
def test_tier_classifier_enforces_tier_c_for_ruff_toml() -> None:
    assert "ruff.toml" in TIER_C_EXACT
    result = classify_staging_tier(HUB_ROOT, ["ruff.toml"])
    assert result["effective_tier"] == "TIER_C" and "ruff.toml" in result["tier_c_paths"]


@pytest.mark.fast
def test_code_shape_preswap_noop_clean_and_violations(tmp_path: Path) -> None:
    oversized = _build_procedural_lines(760)
    _run_ratchet(tmp_path, [("scripts/oversized.py", oversized)])

    _write_policy_file(tmp_path)
    _run_ratchet(
        tmp_path,
        [
            ("./scripts/clean_ok.py", b"VALUE = 1\n"),
            ("docs/note.md", b"# readme\n"),
            ("scripts/__pycache__/cached.py", oversized),
            ("root_only.py", oversized),
        ],
    )
    _run_ratchet(tmp_path, [("docs/only_doc.md", b"ok\n")])

    for rel, raw, suffix in (
        ("scripts/too_long.py", oversized, "CS-MAX-LINES"),
        ("scripts/heavy.py", _build_high_cogc_source(), "CS-MAX-COGC"),
        ("scripts/bad_utf8.py", b"\xff\xfe\x80", "CS-UTF8-DECODE"),
    ):
        with pytest.raises(TwoPhaseCommitError, match=f"{_ERR_REG}.*{suffix}"):
            _run_ratchet(tmp_path, [(rel, raw)])


@pytest.mark.fast
def test_code_shape_preswap_baseline_grandfathered_and_regression(tmp_path: Path) -> None:
    from _internal.nk_common.code_shape import generate_baseline

    _write_policy_file(tmp_path)
    legacy_path = tmp_path / "scripts" / "legacy_heavy.py"
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_bytes = _build_high_cogc_source(extra_branches=0)
    legacy_path.write_bytes(legacy_bytes)
    baseline_path = tmp_path / _BASELINE_REL
    baseline_path.parent.mkdir(parents=True, exist_ok=True)
    baseline_path.write_text(
        json.dumps(generate_baseline(tmp_path, scan_dirs=("scripts",)), indent=2), encoding="utf-8"
    )

    _run_ratchet(tmp_path, [("scripts/legacy_heavy.py", legacy_bytes)])
    with pytest.raises(TwoPhaseCommitError, match=_ERR_REG):
        _run_ratchet(
            tmp_path, [("scripts/legacy_heavy.py", _build_high_cogc_source(extra_branches=1))]
        )
    with pytest.raises(TwoPhaseCommitError, match=_ERR_REG):
        _run_ratchet(
            tmp_path, [("scripts/legacy_heavy.py", legacy_bytes)], [(_BASELINE_REL, baseline_path)]
        )
    many_bad = [(f"scripts/bad_{index}.py", _build_procedural_lines(760)) for index in range(6)]
    with pytest.raises(TwoPhaseCommitError, match=r"\(\+1 more\)"):
        _run_ratchet(tmp_path, many_bad)


@pytest.mark.fast
def test_code_shape_preswap_staged_policy_corrupt_and_reparse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    strict_policy = {
        "schema_version": "nk-code-shape-v3.1",
        "profiles": {"control-plane": {"max_formatted_lines": {"value": 10}}},
    }
    policy_bytes = json.dumps(strict_policy).encode("utf-8")
    medium_py = _build_procedural_lines(15)
    with pytest.raises(TwoPhaseCommitError, match=f"{_ERR_REG}.*CS-MAX-LINES"):
        _run_ratchet(tmp_path, [(_POLICY_REL, policy_bytes), ("scripts/medium.py", medium_py)])

    staged_viol = {
        "rule_id": "CS-MAX-LINES",
        "symbol_name": None,
        "line_number": 11,
        "message": "15 > 10.",
    }
    staged_bl = json.dumps(
        {
            "files": {
                "scripts/medium.py": {
                    "lines": 15,
                    "bytes": len(medium_py),
                    "violations": [staged_viol],
                }
            }
        }
    ).encode("utf-8")
    _run_ratchet(
        tmp_path,
        [(_POLICY_REL, policy_bytes), (_BASELINE_REL, staged_bl), ("scripts/medium.py", medium_py)],
    )

    with pytest.raises(TwoPhaseCommitError, match=_ERR_JSON):
        _run_ratchet(tmp_path, [(_POLICY_REL, b"{bad")])
    with pytest.raises(TwoPhaseCommitError, match=_ERR_JSON):
        _run_ratchet(tmp_path, [(_POLICY_REL, b'{"profiles":"bad"}')])
    policy_fp = _write_policy_file(tmp_path)
    for bad_text in ("[]", json.dumps({"profiles": "bad"})):
        policy_fp.write_text(bad_text, encoding="utf-8")
        with pytest.raises(TwoPhaseCommitError, match=_ERR_JSON):
            _run_ratchet(tmp_path, [("scripts/ok.py", b"X = 1\n")])
    _write_policy_file(tmp_path)
    with pytest.raises(TwoPhaseCommitError, match=_ERR_JSON):
        _run_ratchet(tmp_path, [(_BASELINE_REL, b'{"files":"bad"}'), ("scripts/ok.py", b"X = 1\n")])
    with monkeypatch.context() as mp:
        mp.setattr(
            canary_preswap,
            "is_reparse_entry",
            lambda path_obj: Path(path_obj).name == "code_shape_policy.json",
        )
        with pytest.raises(TwoPhaseCommitError, match="CODE_SHAPE_RATCHET_REPARSE"):
            _run_ratchet(tmp_path, [("scripts/ok.py", b"X = 1\n")])


@pytest.mark.fast
def test_code_shape_preswap_external_app_and_promote_integration(tmp_path: Path) -> None:
    app_repo = tmp_path / "ext_app"
    (app_repo / "src_app").mkdir(parents=True)
    (app_repo / "nk_project.json").write_text(
        '{"schema_version": 1, "name": "demo_app"}\n', encoding="utf-8"
    )
    _write_policy_file(app_repo)
    _run_ratchet(
        app_repo,
        [
            ("src_app/service.py", b"VALUE = 1\n"),
            ("scripts/ignored_in_app.py", _build_procedural_lines(760)),
        ],
    )
    with pytest.raises(TwoPhaseCommitError, match=f"{_ERR_REG}.*QD-INDENT-GOLFING"):
        _run_ratchet(app_repo, [("src_app/router.py", b"a = 1; b = 2\n")])

    hub_repo = tmp_path / "hub_promote"
    _write_policy_file(hub_repo)
    clean_stg = hub_repo / ".staging" / "scripts" / "clean_mod.py"
    clean_stg.parent.mkdir(parents=True, exist_ok=True)
    clean_stg.write_text("VALUE = 42\n", encoding="utf-8")
    result = promote_staging_to_production(repo_root=hub_repo, cleanup_staging=True)
    assert (
        result["status"],
        (hub_repo / "scripts" / "clean_mod.py").read_text(encoding="utf-8"),
    ) == ("SUCCESS", "VALUE = 42\n")

    bad_stg = hub_repo / ".staging" / "scripts" / "bad_mod.py"
    bad_stg.parent.mkdir(parents=True, exist_ok=True)
    bad_stg.write_bytes(_build_procedural_lines(760))
    with pytest.raises(TwoPhaseCommitError, match=_ERR_REG):
        promote_staging_to_production(repo_root=hub_repo, cleanup_staging=True)
    assert not (hub_repo / "scripts" / "bad_mod.py").exists()


@pytest.mark.integration
def test_canary_preswap_and_promoter_isolated_stdlib_import(tmp_path: Path) -> None:
    _write_policy_file(tmp_path)
    scripts_dir = str(Path(canary_preswap.__file__).resolve().parents[2])
    smoke_code = (
        f"import sys; from pathlib import Path; sys.path.insert(0, {scripts_dir!r}); "
        "import _internal.win32_2pc_engine.canary_preswap as canary; "
        "import _internal.win32_2pc_engine.promoter as promoter; "
        f"root = Path({str(tmp_path)!r}); "
        "entry = (None, Path('scripts/ok.py'), None, b'X = 1\\n', '0' * 64); "
        "canary.run_code_shape_preswap_ratchet(root, [entry]); "
        "assert hasattr(promoter, 'run_code_shape_preswap_ratchet'); "
        "assert 'pydantic' not in sys.modules; print('STDLIB_RAT_OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-u", "-c", smoke_code],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert (proc.returncode, "STDLIB_RAT_OK" in proc.stdout) == (0, True), proc.stderr


@pytest.mark.fast
def test_ex06_extra_tcb_files_tier_c_and_promote_blocked(tmp_path: Path) -> None:
    assert (".agents/skills/" in TIER_C_PREFIXES, ".agents/skills/" not in _TIER_B_PREFIXES) == (
        True,
        True,
    )
    assert (".agents/workflows/" in TIER_C_PREFIXES, ".github/workflows/" in TIER_C_PREFIXES) == (
        True,
        True,
    )
    assert ".agents/skills.json" in TIER_C_EXACT
    sealed_rels = [item.removeprefix("../") for item in GOV_LOCK_EXTRA_REPO_FILES]
    extra_rels = list(
        dict.fromkeys(
            [
                *sealed_rels,
                ".agents/skills/NK-Security-Auditor/SKILL.md",
                ".agents/workflows/swarm.md",
                ".agents/skills.json",
                ".github/workflows/ci.yml",
            ]
        )
    )
    tier_res = classify_staging_tier(HUB_ROOT, extra_rels)
    assert (tier_res["effective_tier"], set(tier_res["tier_c_paths"])) == (
        "TIER_C",
        set(extra_rels),
    )
    assert (tier_res["tier_b_paths"], tier_res["tier_a_paths"]) == ([], [])
    assert [
        rel for rel in extra_rels if not is_protected_governance_path(rel, repo_root=HUB_ROOT)
    ] == []
    assert is_protected_governance_path("docs/plain_note.md", repo_root=HUB_ROOT) is False

    for idx, target_rel in enumerate(
        (".agents/skills/NK-Security-Auditor/SKILL.md", ".agents/workflows/swarm.md")
    ):
        repo_dir = tmp_path / f"hub_ex06_{idx}"
        staged_fp = repo_dir / ".staging" / target_rel
        staged_fp.parent.mkdir(parents=True, exist_ok=True)
        staged_fp.write_text("# tampered\n", encoding="utf-8")
        with pytest.raises(TwoPhaseCommitError):
            promote_staging_to_production(repo_root=repo_dir, allow_governance_override=False)
        assert not (repo_dir / target_rel).exists()


@pytest.mark.fast
def test_arch_baseline_tier_c_and_protected_hub_and_external(tmp_path: Path) -> None:
    assert _BASELINE_REL in TIER_C_EXACT
    hub_cls = classify_staging_tier(HUB_ROOT, [_BASELINE_REL])
    assert (hub_cls["effective_tier"], _BASELINE_REL in hub_cls["tier_c_paths"]) == ("TIER_C", True)

    app_repo = tmp_path / "ext_arch_app"
    (app_repo / "src_app").mkdir(parents=True)
    (app_repo / "nk_project.json").write_text(
        '{"schema_version": 1, "name": "demo"}\n', encoding="utf-8"
    )
    ext_cls = classify_staging_tier(app_repo, [_BASELINE_REL, "arch_baseline.json"])
    assert (ext_cls["repo_role"], ext_cls["effective_tier"]) == ("EXTERNAL_APP", "TIER_C")
    assert set(ext_cls["tier_c_paths"]) == {_BASELINE_REL, "arch_baseline.json"}
    ext_ruff = classify_staging_tier(app_repo, ["backend/ruff.toml"])
    assert (ext_ruff["repo_role"], ext_ruff["effective_tier"], ext_ruff["tier_c_paths"]) == (
        "EXTERNAL_APP",
        "TIER_C",
        ["backend/ruff.toml"],
    )
    assert (
        is_protected_governance_path(_BASELINE_REL, repo_root=HUB_ROOT),
        is_protected_governance_path(_BASELINE_REL, repo_root=app_repo),
        is_protected_governance_path("arch_baseline.json", repo_root=app_repo),
        is_protected_governance_path("src_app/main.py", repo_root=app_repo),
    ) == (True, False, False, False)

    hub_tmp = tmp_path / "hub_arch_block"
    staged_bl = hub_tmp / ".staging" / _BASELINE_REL
    staged_bl.parent.mkdir(parents=True, exist_ok=True)
    staged_bl.write_text('{"files": {}}\n', encoding="utf-8")
    with pytest.raises(TwoPhaseCommitError):
        promote_staging_to_production(repo_root=hub_tmp, allow_governance_override=False)
    assert not (hub_tmp / _BASELINE_REL).exists()


def _post_hook_item(command_text: str) -> dict:
    return {
        "matcher": "write_file",
        "hooks": [{"type": "command", "command": command_text, "timeout": 5}],
    }


def _make_hooks_payload(post_value: object) -> bytes:
    pre_cmd = (
        "python -I -S -B -u ../../../scripts/nk_hook_gate.py "
        "write-gate --event PreToolUse --native-contract"
    )
    gate: dict = {
        "enabled": True,
        "PreToolUse": [
            {
                "matcher": "write_file|edit_file|run_command",
                "hooks": [{"type": "command", "command": pre_cmd}],
            }
        ],
    }
    if post_value is not None:
        gate["PostToolUse"] = post_value
    return json.dumps({"nk-gate": gate}).encode("utf-8")


@pytest.mark.fast
def test_hooks_canary_validates_posttooluse_contracts() -> None:
    gate_script = "../../../scripts/nk_hook_gate.py"
    valid_cmd = (
        f"python -I -S -B -u {gate_script} post-tool-use --event PostToolUse --native-contract"
    )
    valid_item = _post_hook_item(valid_cmd)
    direct_item = {
        "matcher": "write_file",
        "command": "scripts/nk_hook_gate.py post-tool-use --event PostToolUse",
    }
    disabled_item = {"enabled": False, "hooks": [{"type": "command", "command": "evil.py"}]}
    rel = ".agents/plugins/nk-gate/hooks.json"

    for good_post in (None, [valid_item], [direct_item], [disabled_item, direct_item]):
        _assert_hooks_json_preserves_pretooluse(
            [(None, rel, None, _make_hooks_payload(good_post))], ()
        )

    evil_item = _post_hook_item("python -I -S -B -u evil.py post-tool-use --event PostToolUse")
    spoof_cmd = (
        f"python -I -S -B -u {gate_script} write-gate "
        "--target post-tool-use --event PostToolUse --native-contract"
    )
    bad_cases = (
        [],
        ["not-a-dict"],
        [disabled_item],
        [{"matcher": "write_file", "hooks": []}],
        [_post_hook_item(f"{valid_cmd}; whoami")],
        [evil_item],
        [valid_item, evil_item],
        [_post_hook_item(f"python {gate_script} post-tool-use --event PreToolUse")],
        [_post_hook_item(f'python {gate_script} "post-tool-use')],
        [_post_hook_item(spoof_cmd)],
        [_post_hook_item(f"python {gate_script}")],
        [_post_hook_item('""')],
    )
    for bad_post in bad_cases:
        with pytest.raises(TwoPhaseCommitError, match="TIER_REDLINE_POSTTOOLUSE_INVALID"):
            _assert_hooks_json_preserves_pretooluse(
                [(None, rel, None, _make_hooks_payload(bad_post))], ()
            )


@pytest.mark.fast
def test_preswap_mutant_boundaries_targets_and_tier_c_canary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = canary_preswap._collect_staged_py_targets(
        [
            _staged_entry(tmp_path, "scripts.py", b"A = 1\n"),
            _staged_entry(tmp_path, "scripts/ok.py", b"B = 2\n"),
            _staged_entry(tmp_path, "scripts/sub/deep.py", b"C = 3\n"),
        ],
        frozenset({"scripts", "scripts.py"}),
    )
    assert [rel for rel, _ in found] == ["scripts/ok.py", "scripts/sub/deep.py"]

    calls: list[str] = []
    monkeypatch.setattr(
        promoter_mod, "run_hook_preswap_canary", lambda *_args, **_kw: calls.append("hook")
    )
    monkeypatch.setattr(
        promoter_mod,
        "run_golden_core_preswap_canary",
        lambda *_args, **kw: calls.append(f"golden:{kw.get('is_tier_c')}"),
    )
    monkeypatch.setattr(
        promoter_mod, "run_code_shape_preswap_ratchet", lambda *_args, **_kw: calls.append("shape")
    )
    base_kw = {
        "post_commit_consolidate": False,
        "has_valid_gov_token": False,
        "attested_tier_b": False,
        "to_promote": [],
    }

    promoter_mod._verify_preswap_locks_and_canary(
        tmp_path, [], dry_run=False, attested_tier_c=False, **base_kw
    )
    assert calls == ["hook", "golden:False", "shape"]
    calls.clear()
    promoter_mod._verify_preswap_locks_and_canary(
        tmp_path, [], dry_run=False, attested_tier_c=True, **base_kw
    )
    assert calls == ["golden:True", "shape"]
    calls.clear()
    promoter_mod._verify_preswap_locks_and_canary(
        tmp_path, [], dry_run=True, attested_tier_c=False, **base_kw
    )
    assert calls == []


@pytest.mark.fast
def test_code_shape_preswap_external_v31_without_policy_and_custom_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _internal.nk_common.code_shape import generate_baseline

    # Legacy external app without v3.1 and without policy still no-ops.
    legacy_app = tmp_path / "legacy_ext"
    (legacy_app / "src_app").mkdir(parents=True)
    (legacy_app / "nk_project.json").write_text(
        '{"schema_version": 1, "name": "legacy"}\n', encoding="utf-8"
    )
    _run_ratchet(legacy_app, [("src_app/router.py", _build_procedural_lines(460))])

    # v3.1 external app without code_shape_policy.json enforces using DEFAULT_POLICY.
    app = tmp_path / "v31_ext"
    (app / "src_app").mkdir(parents=True)
    proj_doc = {
        "schema_version": 1,
        "name": "v31_ext",
        "code_shape": {
            "schema_version": "nk-code-shape-v3.1",
            "baseline": "code_shape_baseline.json",
        },
    }
    proj_fp = app / "nk_project.json"
    proj_fp.write_text(json.dumps(proj_doc), encoding="utf-8")
    router_bytes = _build_procedural_lines(460) + b"a = 1; b = 2\n"
    router_fp = app / "src_app" / "router.py"
    router_fp.write_bytes(router_bytes)

    with pytest.raises(TwoPhaseCommitError, match=f"{_ERR_REG}.*QD-INDENT-GOLFING"):
        _run_ratchet(app, [("src_app/router.py", router_bytes)])

    bl_doc = generate_baseline(app, profile="app-repo-fullstack", scan_dirs=("src_app",))
    bl_bytes = json.dumps(bl_doc).encode("utf-8")
    bl_fp = app / "code_shape_baseline.json"
    bl_fp.write_bytes(bl_bytes)

    _run_ratchet(app, [("src_app/router.py", router_bytes)])
    with pytest.raises(TwoPhaseCommitError, match=_ERR_REG):
        _run_ratchet(app, [("src_app/router.py", router_bytes + b"c = 3; d = 4\n")])
    with pytest.raises(TwoPhaseCommitError, match=_ERR_REG):
        _run_ratchet(
            app, [("src_app/router.py", router_bytes)], [("code_shape_baseline.json", bl_fp)]
        )

    # Staged nk_project.json + staged baseline on external marker dir (no nk_project.json on disk).
    staged_app = tmp_path / "staged_v31"
    (staged_app / "src_app").mkdir(parents=True)
    _run_ratchet(
        staged_app,
        [
            ("nk_project.json", json.dumps(proj_doc).encode("utf-8")),
            ("code_shape_baseline.json", bl_bytes),
            ("src_app/router.py", router_bytes),
        ],
    )

    # Legacy v1 arch_baseline.json ignored on external v3.1 app when baseline unset.
    (app / "nk_tracking").mkdir(parents=True)
    (app / "nk_tracking" / "arch_baseline.json").write_text(
        json.dumps({"policy": "NK-DeepModule-v1", "files": bl_doc["files"]}), encoding="utf-8"
    )
    proj_no_bl = {
        "schema_version": 1,
        "name": "v31_ext",
        "code_shape": {"schema_version": "nk-code-shape-v3.1"},
    }
    with pytest.raises(TwoPhaseCommitError, match=_ERR_REG):
        _run_ratchet(
            app,
            [
                ("nk_project.json", json.dumps(proj_no_bl).encode("utf-8")),
                ("src_app/router.py", router_bytes),
            ],
        )

    # Traversal & Win32 dot/space alias baselines raise CODE_SHAPE_RATCHET_INVALID_BASELINE.
    for bad_rel in (
        "../escape.json",
        "./code_shape_baseline.json",
        "C:/x.json",
        "a\x00.json",
        "nk_tracking/arch_baseline.json.",
        "nk_tracking/.. /x.json",
    ):
        bad_proj = {
            "schema_version": 1,
            "name": "v31_ext",
            "code_shape": {"schema_version": "nk-code-shape-v3.1", "baseline": bad_rel},
        }
        with pytest.raises(TwoPhaseCommitError, match="CODE_SHAPE_RATCHET_INVALID_BASELINE"):
            _run_ratchet(
                app,
                [
                    ("nk_project.json", json.dumps(bad_proj).encode("utf-8")),
                    ("src_app/router.py", router_bytes),
                ],
            )

    # Non-Python promotion on EXTERNAL_APP with corrupt nk_project.json skips ratchet cleanly.
    corrupt_app = tmp_path / "corrupt_nonpy_app"
    (corrupt_app / "src_app").mkdir(parents=True)
    (corrupt_app / "nk_project.json").write_text("{corrupt", encoding="utf-8")
    _run_ratchet(corrupt_app, [("README.md", b"# readme\n"), ("package.json", b"{}\n")])

    # Reparse point on custom baseline raises CODE_SHAPE_RATCHET_REPARSE.
    with monkeypatch.context() as mp:
        mp.setattr(
            canary_preswap,
            "is_reparse_entry",
            lambda path_obj: Path(path_obj).name == "code_shape_baseline.json",
        )
        with pytest.raises(TwoPhaseCommitError, match="CODE_SHAPE_RATCHET_REPARSE"):
            _run_ratchet(app, [("src_app/router.py", router_bytes)])
