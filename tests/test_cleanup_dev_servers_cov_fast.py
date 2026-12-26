# -*- coding: utf-8 -*-
"""Fast branch coverage tests for safe_cleanup_dev_servers process helpers and CLI."""

from __future__ import annotations

import json
import os
import types
from pathlib import Path
from typing import List

import pytest

from tests.conftest import call_script_main_captured
import _internal.safe_cleanup_dev_servers as scds
from _internal.safe_cleanup_dev_servers import process_helpers as ph

pytestmark = pytest.mark.fast


@pytest.fixture(autouse=True)
def _isolate_cleanup_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    la = tmp_path / "_nk_la"
    la.mkdir(exist_ok=True)
    monkeypatch.setenv("NK_PARALLEL_DIR", str(la / "parallel"))


def test_load_cabina_ports_and_port_coercion(tmp_path: Path) -> None:
    ws = tmp_path / "hub"
    ws.mkdir()
    assert ph._load_cabina_ports(ws) == (8001, 8002, 8007)

    cab_json = tmp_path / "NK_Cabina" / "cabina.json"
    cab_json.parent.mkdir(parents=True)
    cab_json.write_text(
        json.dumps({"repos": [{"port": 8101}, {"port": True}, {"port": 80}, {"port": 8102}]}),
        encoding="utf-8",
    )
    assert ph._load_cabina_ports(ws) == (8101, 8102)

    cab_json.write_text("{corrupt", encoding="utf-8")
    assert ph._load_cabina_ports(ws) == (8001, 8002, 8007)

    ports: List[int] = []
    assert ph._append_valid_port(ports, 0) is False
    assert ph._append_valid_port(ports, 8080) is True
    assert ph._append_valid_port(ports, 8080) is True
    assert ports == [8080]

    assert ph._coerce_port_item(True, False) is None
    assert ph._coerce_port_item("8081", False) == 8081
    assert ph._coerce_port_item("abc", False) is None
    assert ph._coerce_port_item(object(), False) is None
    with pytest.raises(ValueError):
        ph._coerce_port_item("80", True)


def test_path_matching_cim_parsing_and_online_protection(tmp_path: Path) -> None:
    assert ph._is_subpath_str("", "c:\\ws") is False
    assert ph._is_subpath_str("c:\\ws\\sub", "c:\\ws") is True
    assert ph._is_subpath_str("c:\\ws2", "c:\\ws") is False
    assert ph._cmd_mentions_norm_root("", "c:\\ws") is False
    assert ph._cmd_mentions_norm_root("python c:\\ws\\app.py", "c:\\ws") is True

    rows_single = ph._parse_cim_json_rows(
        json.dumps(
            {
                "ProcessId": 123,
                "Name": "Python.exe",
                "CommandLine": "app.py",
                "ExecutablePath": "C:\\py.exe",
            }
        )
    )
    assert rows_single == {123: ("python.exe", "app.py", "c:\\py.exe")}
    rows_list = ph._parse_cim_json_rows(
        json.dumps(["skip", {"ProcessId": True}, {"ProcessId": 45, "Name": "node"}])
    )
    assert rows_list == {45: ("node", "", "")}

    ws = tmp_path / "ws_ext"
    (ws / "NK_External_Projects").mkdir(parents=True)
    norms = ph._iter_external_workspace_norms(ws, include_locale=True)
    assert len(norms) >= 1
    assert ph._process_targets_readonly_online("C:\\NK Proget\\Online\\app", "", "") is True
    assert ph._matches_any_norm_root("c:\\nk proget\\online\\app", "", "", norms) is False
    assert ph._matches_any_norm_root(norms[0] + "\\demo", "", "", norms) is True


def test_psutil_helpers_target_call_and_termination(tmp_path: Path) -> None:
    good_proc = types.SimpleNamespace(exe=lambda: "C:\\python.exe")
    bad_proc = types.SimpleNamespace(exe=lambda: (_ for _ in ()).throw(PermissionError("denied")))
    assert ph._safe_psutil_proc_exe(good_proc) == "C:\\python.exe"
    assert ph._safe_psutil_proc_exe(bad_proc) == ""
    assert ph._read_linux_proc_info(999999999) is None

    assert ph._call_target_fn(lambda pid, ws: pid == 10, 10, tmp_path, True) is True
    assert (
        ph._call_target_fn(lambda pid, ws, strict_scope=False: strict_scope, 10, tmp_path, True)
        is True
    )

    assert ph._port_in_filter(8000, None, {8000}) is True
    assert ph._port_in_filter(8005, (8000, 8010), None) is True
    assert ph._port_in_filter(9000, (8000, 8010), None) is False

    conns = [
        types.SimpleNamespace(status="LISTEN", laddr=types.SimpleNamespace(port=8000), pid=4242),
        types.SimpleNamespace(
            status="ESTABLISHED", laddr=types.SimpleNamespace(port=8000), pid=4243
        ),
        types.SimpleNamespace(
            status="LISTEN", laddr=types.SimpleNamespace(port=8000), pid=os.getpid()
        ),
        types.SimpleNamespace(status="LISTEN", laddr=types.SimpleNamespace(port=8001), pid=4244),
    ]
    fake_ps = types.SimpleNamespace(CONN_LISTEN="LISTEN", net_connections=lambda kind="inet": conns)
    found = ph._collect_psutil_pids(
        fake_ps,
        lambda pid, _ws: pid == 4242,
        tmp_path,
        False,
        None,
        {8000, 8001},
        leased_ports={8001},
    )
    assert found == {4242}

    slept: List[float] = []
    fake_time = types.SimpleNamespace(sleep=lambda s: slept.append(s))
    assert ph._terminate_target_pids(set(), False, lambda _p: True, fake_time) == []
    assert ph._terminate_target_pids({111}, True, lambda _p: True, fake_time) == []
    assert ph._terminate_target_pids({111, 222}, False, lambda p: p == 111, fake_time) == [111]
    assert slept == [0.3]


def test_kill_psutil_tree_print_text_and_strict_resolution(
    capsys: pytest.CaptureFixture[str],
) -> None:
    killed: List[str] = []
    child_ok = types.SimpleNamespace(kill=lambda: killed.append("c1"))
    child_err = types.SimpleNamespace(kill=lambda: (_ for _ in ()).throw(RuntimeError("gone")))
    parent = types.SimpleNamespace(
        children=lambda recursive=True: [child_ok, child_err], kill=lambda: killed.append("p")
    )
    ps_ok = types.SimpleNamespace(Process=lambda _pid: parent)
    assert ph._kill_psutil_tree(ps_ok, 999) is True
    assert killed == ["c1", "p"]

    ps_nometh = types.SimpleNamespace(Process=lambda _pid: types.SimpleNamespace())
    assert ph._kill_psutil_tree(ps_nometh, 999) is False
    ps_err = types.SimpleNamespace(Process=lambda _pid: (_ for _ in ()).throw(OSError("no proc")))
    assert ph._kill_psutil_tree(ps_err, 999) is False
    ph._kill_single_child(types.SimpleNamespace(kill="not_callable"))

    ph._print_cleanup_text([8000], set(), [], False)
    ph._print_cleanup_text([8000], {10}, [], True)
    ph._print_cleanup_text([8000], {10, 20}, [10], False)
    out = capsys.readouterr().out
    assert "DRY-RUN" in out
    assert "TERMINATO" in out
    assert "ERRORE" in out
    assert ph._resolve_effective_strict(None, "lane1", None) is True
    assert ph._resolve_effective_strict(None, None, False) is False


def test_parse_ports_scan_lines_workspace_match_and_kill_di(tmp_path: Path) -> None:
    assert scds.parse_ports_arg("8001,8002", strict=True) == [8001, 8002]
    with pytest.raises(ValueError):
        scds.parse_ports_arg("  ", strict=True)
    with pytest.raises(ValueError):
        scds.parse_ports_arg([], strict=True)

    assert scds._parse_scan_line_pairs("TCP 127.0.0.1:8000 0.0.0.0:0 LISTENING 4321") == [
        (8000, 4321)
    ]
    assert scds._parse_scan_line_pairs("TCP 127.0.0.1:bad 0.0.0.0:0 LISTENING 4321") == []
    assert scds._parse_scan_line_pairs(
        'LISTEN 0 128 [::1]:8080 [::]:* users:(("node",pid=555,fd=3))'
    ) == [(8080, 555)]
    assert scds._parse_scan_line_pairs("LISTEN 0 128 [::1]:bad [::]:*") == []

    ws = tmp_path / "ws_match"
    ws.mkdir()
    ws_low = os.path.realpath(str(ws)).lower().replace("/", "\\").rstrip("\\")
    assert scds._matches_workspace_paths("notepad.exe", "notepad", ws_low, "", ws) is False
    assert (
        scds._matches_workspace_paths(
            "python.exe", "uvicorn app", ws_low, "", ws, strict_scope=True
        )
        is True
    )
    assert (
        scds._matches_workspace_paths(
            "python.exe", "uvicorn app", "C:\\other_place", "", ws, strict_scope=True
        )
        is False
    )


def test_get_pids_di_and_kill_pid_tree_branches(tmp_path: Path) -> None:
    ws = tmp_path / "ws_kill"
    ws.mkdir()
    pids_via_netstat = scds.get_pids_listening_on_ports(
        [8000],
        workspace_root=ws,
        platform_name="win32",
        netstat_fn=lambda **_kw: {7777},
    )
    assert pids_via_netstat == {7777}

    assert scds.kill_pid_tree(0) is False
    assert scds.kill_pid_tree(os.getpid()) is False
    assert (
        scds.kill_pid_tree(
            99999,
            platform_name="win32",
            run_sub_fn=lambda _cmd, timeout=5.0: types.SimpleNamespace(returncode=0),
        )
        is True
    )
    ps_lin = types.SimpleNamespace(
        Process=lambda _pid: types.SimpleNamespace(
            children=lambda recursive=True: [], kill=lambda: None
        )
    )
    assert scds.kill_pid_tree(99999, platform_name="linux", psutil_mod=ps_lin) is True


def test_lease_ops_and_cli_main_end_to_end(tmp_path: Path) -> None:
    ws = tmp_path / "lease_ws"
    ws.mkdir()
    rc_bad, out_bad, _ = call_script_main_captured(scds, ["--ports", "invalid", "--json"])
    assert (rc_bad, json.loads(out_bad)["status"]) == (2, "ERROR")

    rc_reg, out_reg, _ = call_script_main_captured(
        scds,
        [
            "--workspace-root",
            str(ws),
            "--lane-id",
            "l_demo",
            "--lease-op",
            "register",
            "--pid",
            str(os.getpid()),
            "--ports",
            "8111",
            "--json",
        ],
    )
    assert (rc_reg, json.loads(out_reg)["lease_op"]) == (0, "register")

    rc_list, out_list, _ = call_script_main_captured(
        scds, ["--workspace-root", str(ws), "--lane-id", "l_demo", "--lease-op", "list", "--json"]
    )
    list_doc = json.loads(out_list)
    assert (rc_list, list_doc["count"]) == (0, 1)

    rc_rel, out_rel, _ = call_script_main_captured(
        scds,
        ["--workspace-root", str(ws), "--lane-id", "l_demo", "--lease-op", "release", "--json"],
    )
    assert (rc_rel, json.loads(out_rel)["released_count"]) == (0, 1)

    rc_dry, out_dry, _ = call_script_main_captured(
        scds,
        [
            "--workspace-root",
            str(ws),
            "--lane-id",
            "l_demo",
            "--ports",
            "59991",
            "--dry-run",
            "--json",
        ],
    )
    assert (rc_dry, json.loads(out_dry)["dry_run"]) == (0, True)
