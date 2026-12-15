# -*- coding: utf-8 -*-
"""Test E2E integration Wave 1 (WS-1 + WS-4a): CLI subprocess -I -S, seal-local, --build-release-zip, clean-room install."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace
import zipfile
from pathlib import Path

import pytest

from _internal.nk_common import governance_seal as gs
from _internal.nk_common import oracle_lock as ol
from tests.conftest import call_script_main_captured, load_nk_script_module
from tests.fakes.sovereign_fakes import FakeWorkspaceBuilder

pytestmark = [pytest.mark.integration, pytest.mark.grid_g1]
_HUB_ROOT = Path(__file__).resolve().parents[1]


def _fast_link_or_copy(src: str, dst: str) -> str:
    if os.path.exists(dst):
        os.unlink(dst)
    try:
        os.link(src, dst)
        return dst
    except OSError:
        return shutil.copy2(src, dst)


def _copy_live_mcp_hub(dst_hub: Path) -> Path:
    hub = FakeWorkspaceBuilder.make_hub(dst_hub)
    src_scripts = _HUB_ROOT / "scripts"
    for rel in (
        "__init__.py",
        "_boot.py",
        "nk_sovereign_mcp.py",
        "win32_2pc_engine.py",
        "_internal/__init__.py",
    ):
        src = src_scripts / rel
        if src.is_file():
            dst = hub / "scripts" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            _fast_link_or_copy(str(src), str(dst))
    for pkg in ("schemas", "_internal/nk_common", "_internal/nk_sovereign_mcp", "_internal/win32_2pc_engine", "_internal/nk_transcript_tools"):
        src_p = src_scripts / pkg
        dst_p = hub / "scripts" / pkg
        if src_p.is_dir():
            shutil.copytree(src_p, dst_p, copy_function=_fast_link_or_copy, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"), dirs_exist_ok=True)
    hooks_dst = hub / ".agents" / "plugins" / "nk-gate" / "hooks.json"
    hooks_dst.parent.mkdir(parents=True, exist_ok=True)
    _fast_link_or_copy(str(_HUB_ROOT / ".agents" / "plugins" / "nk-gate" / "hooks.json"), str(hooks_dst))
    for rel_doc in ("install.ps1", "install.sh", "root_bridge_AGENTS.md"):
        doc_dst = hub / "nk_docs_and_setup" / rel_doc
        doc_dst.parent.mkdir(parents=True, exist_ok=True)
        _fast_link_or_copy(str(_HUB_ROOT / "nk_docs_and_setup" / rel_doc), str(doc_dst))
    fmap = ol.scan_directory_lf_hashes(hub / "scripts")
    fmap.update(gs.collect_extra_governance_tcb_hashes(hub))
    ol.write_oracle_lock_manifest(hub / "nk_tracking" / "governance_lock.json", hub / "scripts", fmap, sign_hmac=False)
    return hub


@pytest.fixture
def clean_room_bundle(tmp_path: Path) -> SimpleNamespace:
    hub = _copy_live_mcp_hub(tmp_path / "src_hub")
    out_zip = tmp_path / "NK_Hub_OneClick_Package.zip"
    rc_pkg, out_pkg, _ = call_script_main_captured(
        load_nk_script_module("nk_session_handoff"),
        ["--root", str(hub), "--build-release-zip", str(out_zip), "--json"],
    )
    res_pkg = SimpleNamespace(returncode=rc_pkg, stdout=out_pkg)
    clean_ws = tmp_path / "clean_ws"
    clean_ex06 = tmp_path / "clean_localappdata"
    clean_ex06.mkdir(parents=True)
    if out_zip.is_file():
        with zipfile.ZipFile(out_zip, "r") as zf:
            zf.extractall(clean_ws)
    env_clean = {k: v for k, v in os.environ.items() if k in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP", "TMPDIR", "HOME", "XDG_DATA_HOME")}
    env_clean.update({"LOCALAPPDATA": str(clean_ex06), "NK_TEST_EX06_ROOT": str(clean_ex06), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"})
    return SimpleNamespace(res_pkg=res_pkg, out_zip=out_zip, clean_hub=clean_ws / "NK_Hub", clean_ex06=clean_ex06, env_clean=env_clean)


def test_ws1_clean_room_install_and_release_zip_e2e(clean_room_bundle: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """[WS-1] Build ZIP -> estrai in clean-room con EX-06 vuoto -> --manifest-only -> seal-local -> MCP -I -S JSON-RPC ok."""
    assert clean_room_bundle.res_pkg.returncode == 0
    assert json.loads(clean_room_bundle.res_pkg.stdout)["status"] == "PACKAGED"

    mcp_py = str(clean_room_bundle.clean_hub / "scripts" / "nk_sovereign_mcp.py")
    tr_mod = load_nk_script_module("nk_transcript_tools")
    diag_before = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", mcp_py, "--repo-root", str(clean_room_bundle.clean_hub), "--diagnose-lock"], capture_output=True, text=True, encoding="utf-8", env=clean_room_bundle.env_clean, timeout=20)
    assert (diag_before.returncode, json.loads(diag_before.stdout)["status"]) == (1, "DEGRADED_RECOVERY_MODE")

    monkeypatch.setenv("NK_TEST_EX06_ROOT", str(clean_room_bundle.clean_ex06))
    monkeypatch.setenv("LOCALAPPDATA", str(clean_room_bundle.clean_ex06))
    man_rc, man_out, _ = call_script_main_captured(tr_mod, ["oracle-lock", "verify", "--root", str(clean_room_bundle.clean_hub), "--lock-file", "nk_tracking/governance_lock.json", "--target", "scripts", "--manifest-only"])
    man_data = json.loads(man_out)
    assert (man_rc, man_data["hmac_status"], man_data["seal_verified"]) == (0, "UNVERIFIED_MANIFEST_ONLY", False)

    seal_rc, seal_out, _ = call_script_main_captured(tr_mod, ["oracle-lock", "seal-local", "--root", str(clean_room_bundle.clean_hub)])
    assert (seal_rc, json.loads(seal_out)["hmac_status"]) == (0, "VERIFIED")
    assert (clean_room_bundle.clean_ex06 / "governance_hmac.key").is_file()
    assert list((clean_room_bundle.clean_ex06 / "seals").glob("governance_lock_*.hmac.json"))

    diag_after = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", mcp_py, "--repo-root", str(clean_room_bundle.clean_hub), "--diagnose-lock"], capture_output=True, text=True, encoding="utf-8", env=clean_room_bundle.env_clean, timeout=20)
    assert (diag_after.returncode, json.loads(diag_after.stdout)["hmac_ok"]) == (0, True)

    rpc_in = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05"}}\n{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}\n'
    rpc_proc = subprocess.run([sys.executable, "-I", "-S", "-B", "-u", mcp_py, "--repo-root", str(clean_room_bundle.clean_hub)], input=rpc_in, capture_output=True, text=True, encoding="utf-8", env=clean_room_bundle.env_clean, timeout=20)
    rpc_lines = [json.loads(ln) for ln in rpc_proc.stdout.splitlines() if ln.strip()]
    assert (rpc_proc.returncode, len(rpc_lines[1]["result"]["tools"])) == (0, 9)
