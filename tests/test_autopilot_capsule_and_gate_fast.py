# -*- coding: utf-8 -*-
"""Test modulari capsula HMAC EX-06 (ADR-0007.2), allowlist RO/backslash (ADR-0007.3) e ADR-0062."""

from __future__ import annotations

import hashlib
import hmac
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

_HUB_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS_DIR = _HUB_ROOT / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

_AP_SUFFIX = "\n\nWhen you are done, call the finish tool with your result."


def _write_transcript(brain_dir: Path, cid: str, prompts: list[str], model: str = "gemini-2.5-pro") -> None:
    tp = brain_dir / cid / ".system_generated" / "logs" / "transcript_full.jsonl"
    tp.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps({"type": "USER_INPUT", "content": p}) for p in prompts]
    if model:
        lines.append(json.dumps({"type": "PLANNER_RESPONSE", "model": model}))
    tp.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_capsule_lease_bind_idempotency_leaf_and_revoke(tmp_path: Path) -> None:
    from _internal.nk_hook_gate.ap_capsule_state import is_active_capsule_conv, sync_capsule_state_from_pretool
    from _internal.nk_night_queue import issue_ap_capsule_lease, revoke_ap_capsule_lease

    hooks_dir, brain_dir, key_path = tmp_path / "hooks", tmp_path / "brain", tmp_path / "queue_hmac.key"
    hooks_dir.mkdir()
    brain_dir.mkdir()
    key_path.write_text("0123456789abcdef" * 4, encoding="utf-8")

    raw_prompt = "Build lane X strictly inside staging."
    prompt_sha = hashlib.sha256(raw_prompt.encode("utf-8")).hexdigest()
    lease = issue_ap_capsule_lease(
        tmp_path,
        {"parent_cid": "parent_orch_1", "prompt_sha256": prompt_sha, "stage": "builder", "ttl_sec": 300},
        hooks_dir=hooks_dir, key_path=key_path, env={},
    )
    lease_path = Path(lease["lease_path"])
    assert lease_path.is_file()

    # Exact single suffix + XML wrapper stripped -> binds child conv_id
    child_cid = "child_cap_01"
    _write_transcript(brain_dir, child_cid, [f"<USER_REQUEST>\n{raw_prompt + _AP_SUFFIX}\n</USER_REQUEST>"], model="gemini-2.5-pro")
    assert sync_capsule_state_from_pretool(child_cid, hooks_dir=hooks_dir, project_root=tmp_path, brain_dir=brain_dir, key_path=key_path) is True
    assert is_active_capsule_conv(child_cid, hooks_dir=hooks_dir) is True
    assert sync_capsule_state_from_pretool(child_cid, hooks_dir=hooks_dir, project_root=tmp_path, brain_dir=brain_dir, key_path=key_path) is True

    # Invalid / default conv_ids exit False cleanly
    assert sync_capsule_state_from_pretool("default_01", hooks_dir=hooks_dir, project_root=tmp_path, brain_dir=brain_dir, key_path=key_path) is False
    assert is_active_capsule_conv("bad/cid", hooks_dir=hooks_dir) is False

    # Parent cannot bind its own lease; second child cannot hijack .bound
    _write_transcript(brain_dir, "parent_orch_1", [raw_prompt + _AP_SUFFIX])
    assert sync_capsule_state_from_pretool("parent_orch_1", hooks_dir=hooks_dir, project_root=tmp_path, brain_dir=brain_dir, key_path=key_path) is False
    _write_transcript(brain_dir, "child_cap_02", [raw_prompt + _AP_SUFFIX])
    assert sync_capsule_state_from_pretool("child_cap_02", hooks_dir=hooks_dir, project_root=tmp_path, brain_dir=brain_dir, key_path=key_path) is False

    # Double suffix must NOT match un-bound lease
    double_cid = "child_double_01"
    _write_transcript(brain_dir, double_cid, [raw_prompt + _AP_SUFFIX + _AP_SUFFIX])
    assert sync_capsule_state_from_pretool(double_cid, hooks_dir=hooks_dir, project_root=tmp_path, brain_dir=brain_dir, key_path=key_path) is False

    # Non-capsule top-level conv persists concrete modelName
    fg_parent = json.loads((hooks_dir / "fastguard_parent_orch_1.json").read_text(encoding="utf-8"))
    assert fg_parent["modelName"] == "gemini-2.5-pro"

    # Auto-revoke on prompt mismatch and on USER_INPUT > 1
    _write_transcript(brain_dir, child_cid, ["Different prompt"])
    assert sync_capsule_state_from_pretool(child_cid, hooks_dir=hooks_dir, project_root=tmp_path, brain_dir=brain_dir, key_path=key_path) is False
    assert is_active_capsule_conv(child_cid, hooks_dir=hooks_dir) is False

    _write_transcript(brain_dir, child_cid, [raw_prompt + _AP_SUFFIX])
    assert sync_capsule_state_from_pretool(child_cid, hooks_dir=hooks_dir, project_root=tmp_path, brain_dir=brain_dir, key_path=key_path) is True
    _write_transcript(brain_dir, child_cid, [raw_prompt + _AP_SUFFIX, "Second user message"])
    assert sync_capsule_state_from_pretool(child_cid, hooks_dir=hooks_dir, project_root=tmp_path, brain_dir=brain_dir, key_path=key_path) is False

    # Revoke deletes lease and sibling .bound
    assert lease_path.with_suffix(".bound").is_file()
    rev = revoke_ap_capsule_lease({"lease_path": str(lease_path)}, hooks_dir=hooks_dir, env={})
    assert rev["removed_lease"] is True and rev["removed_bound"] is True
    assert not lease_path.exists() and not lease_path.with_suffix(".bound").exists()


def test_capsule_rejects_tampered_and_expired_leases(tmp_path: Path) -> None:
    from _internal.nk_common.command_ledger import _read_report_key_bytes
    from _internal.nk_common.io import canonical_json_bytes
    from _internal.nk_hook_gate.ap_capsule_state import _AP_CAPSULE_DOMAIN, sync_capsule_state_from_pretool
    from _internal.nk_night_queue import issue_ap_capsule_lease, revoke_ap_capsule_lease

    hooks_dir, brain_dir, key_path = tmp_path / "hooks", tmp_path / "brain", tmp_path / "queue_hmac.key"
    hooks_dir.mkdir()
    brain_dir.mkdir()
    key_path.write_text("fedcba9876543210" * 4, encoding="utf-8")

    raw_prompt = "Tamper test prompt."
    p_sha = hashlib.sha256(raw_prompt.encode("utf-8")).hexdigest()
    lease = issue_ap_capsule_lease(tmp_path, {"parent_cid": "p_1", "prompt_sha256": p_sha, "ttl_sec": 60}, hooks_dir=hooks_dir, key_path=key_path, env={})
    lp = Path(lease["lease_path"])
    doc = json.loads(lp.read_text(encoding="utf-8"))
    doc["hmac_sha256"] = "0" * 64
    lp.write_text(json.dumps(doc), encoding="utf-8")
    _write_transcript(brain_dir, "c_tamp", [raw_prompt + _AP_SUFFIX])
    assert sync_capsule_state_from_pretool("c_tamp", hooks_dir=hooks_dir, project_root=tmp_path, brain_dir=brain_dir, key_path=key_path) is False
    assert revoke_ap_capsule_lease({"prompt_sha256": p_sha, "nonce": lease["nonce"]}, hooks_dir=hooks_dir, env={})["removed_lease"] is True

    # Real expired lease test: valid HMAC signature + transcript present + past timestamps
    lease2 = issue_ap_capsule_lease(tmp_path, {"parent_cid": "p_1", "prompt_sha256": p_sha, "ttl_sec": 60}, hooks_dir=hooks_dir, key_path=key_path, env={})
    lp2 = Path(lease2["lease_path"])
    doc2 = json.loads(lp2.read_text(encoding="utf-8"))
    doc2.pop("hmac_sha256", None)
    now_ts = time.time()
    doc2["issued_at"], doc2["expires_at"], doc2["ttl_sec"] = now_ts - 300.0, now_ts - 60.0, 60
    kb = _read_report_key_bytes(key_path)
    doc2["hmac_sha256"] = hmac.new(kb, _AP_CAPSULE_DOMAIN + canonical_json_bytes(doc2), hashlib.sha256).hexdigest()
    lp2.write_text(json.dumps(doc2), encoding="utf-8")
    _write_transcript(brain_dir, "c_exp", [raw_prompt + _AP_SUFFIX])
    assert sync_capsule_state_from_pretool("c_exp", hooks_dir=hooks_dir, project_root=tmp_path, brain_dir=brain_dir, key_path=key_path) is False
    assert not lp2.with_suffix(".bound").exists()


def test_write_gate_unified_is_leaf_blocks_active_capsule(monkeypatch: pytest.MonkeyPatch) -> None:
    from _internal.nk_hook_gate import ap_capsule_state
    from _internal.nk_hook_gate.write_gate import evaluate_pre_tool_use

    monkeypatch.setattr(ap_capsule_state, "sync_capsule_state_from_pretool", lambda _cid, **_kw: True)
    cabina_file = _HUB_ROOT.parent / "NK_Cabina" / "state" / "test_marker.json"
    res = evaluate_pre_tool_use(
        {"tool_name": "write_file", "tool_input": {"Path": str(cabina_file), "Content": "{}"}},
        project_root=_HUB_ROOT, conv_id="cap_leaf_test",
    )
    assert res["decision"] == "deny" and res["reason_code"] == "LEAF_CABINA_WRITE_DENIED"


def test_hook_gate_pure_stdlib_isolated_import() -> None:
    code = (
        "import sys; sys.path.insert(0, r'" + str(_SCRIPTS_DIR) + "'); "
        "import _internal.nk_hook_gate.ap_capsule_state, _internal.nk_hook_gate.write_gate; "
        "assert 'pydantic' not in sys.modules; print('OK')"
    )
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", "-c", code], capture_output=True, text=True, timeout=15, check=False)
    assert proc.returncode == 0 and proc.stdout.strip() == "OK"


@pytest.mark.parametrize(
    "cmd",
    [
        r'git -C "C:\Antigravity\NK Proget\Locale\App" status',
        r'git -C "C:\Antigravity\NK Proget\Locale\App" ls-files -o --exclude-standard',
        r'git -C "C:\Antigravity\NK Proget\Locale\App" branch --list',
        r'git -C "C:\Antigravity\NK Proget\Locale\App" tag -l',
        r'git -C "C:\Antigravity\NK Proget\Locale\App" remote show',
        r'Get-ChildItem "C:\Antigravity\NK Proget\Locale\App\src_app" | Select-Object Name',
    ],
)
def test_safe_ro_external_cmd_allows(cmd: str) -> None:
    from _internal.nk_hook_gate.turbo_policy_guard import _is_safe_ro_external_cmd

    assert _is_safe_ro_external_cmd(cmd) is True


@pytest.mark.parametrize(
    "cmd",
    [
        r'Get-ChildItem "C:\Antigravity\NK Proget\Locale\App\src_app" > out.txt',
        r'Get-ChildItem "C:\Antigravity\NK Proget\Locale\App\src_app" | ForEach-Object { $_.Delete() }',
        r'Get-ChildItem "C:\Antigravity\NK Proget\Locale\App\src_app" | % { $_ }',
        r'git -C "C:\Antigravity\NK Proget\Locale\App" -c core.sshCommand=evil status',
        r'git -C "C:\Antigravity\NK Proget\Locale\App" branch -D feat',
        r'git -C "C:\Antigravity\NK Proget\Locale\App" tag pwn',
        r'git -C "C:\Antigravity\NK Proget\Locale\App" ls-files -O',
        r'git -C "C:\Antigravity\NK Proget\Locale\App" diff -o out.txt',
        r'git -C "C:\Antigravity\NK Proget\Locale\App" commit -m "x"',
        r'rg --pre=cat foo "C:\Antigravity\NK Proget\Locale\App"',
        r'Get-Content "C:\Antigravity\NK Proget\Locale\App\a.py" | writeFileSync',
    ],
)
def test_safe_ro_external_cmd_denies(cmd: str) -> None:
    from _internal.nk_hook_gate.turbo_policy_guard import _is_safe_ro_external_cmd

    assert _is_safe_ro_external_cmd(cmd) is False


def test_shell_parser_git_ls_files_o_exemption() -> None:
    from _internal.nk_hook_gate.shell_parser import _extract_output_flag_targets_segment

    assert _extract_output_flag_targets_segment(r'git -C "C:\repo" ls-files -o --exclude-standard') == []
    assert _extract_output_flag_targets_segment(r"git diff -o patch.txt") == ["patch.txt"]
    assert _extract_output_flag_targets_segment(r"curl -o out.txt http://example.com") == ["out.txt"]


def test_trailing_backslash_five_invariants() -> None:
    from _internal.nk_hook_gate import _has_ps_posix_dquote_hazard
    from _internal.nk_hook_gate.shell_tokenize import _tokenize_shell_tokens

    ok_cmd = r'Get-ChildItem "C:\Antigravity\NK Proget\Locale\App\src_app\ui\"'
    assert _has_ps_posix_dquote_hazard(ok_cmd) is False
    assert _tokenize_shell_tokens(ok_cmd) is not None
    ok_single = r"""Get-ChildItem 'alpha''s' "C:\Antigravity\src_app\ui\" """
    assert _has_ps_posix_dquote_hazard(ok_single) is False
    assert _tokenize_shell_tokens(ok_single) is not None
    ok_root = r'Get-ChildItem "C:\"'
    assert _has_ps_posix_dquote_hazard(ok_root) is False

    for bad in (
        r'python "C:\Antigravity\src_app\ui\"',
        r'python "C:\a\" "C:\b\"',
        r'Get-ChildItem "C:\a\""',
        r'Get-ChildItem "C:\Antigravity\$env\ui\"',
        r'Get-ChildItem "C:\Antigravity\src_app\ui\" | Select-Object Name',
        r'Get-ChildItem "C:\Antigravity\src_app\ui\"foo',
    ):
        assert _has_ps_posix_dquote_hazard(bad) is True and _tokenize_shell_tokens(bad) is None
    assert _tokenize_shell_tokens('Get-ChildItem "C:\\Antigravity\\src_app\\ui\\') is None


def test_adr_0062_chain_and_invariants() -> None:
    from _internal.adr_engine.chain_and_prompt import verify_decisions_chain
    from _internal.adr_engine.invariants import evaluate_adr_invariants

    dec_text = (_HUB_ROOT / "DECISIONS.md").read_text(encoding="utf-8")
    chain = verify_decisions_chain(dec_text)
    assert chain["valid"] is True and chain["count"] >= 62 and "## ADR-0062:" in dec_text
    assert evaluate_adr_invariants(_HUB_ROOT, require_invariants_after_id=40) == []
