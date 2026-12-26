# -*- coding: utf-8 -*-
"""Domain suite: janitor restore confinement, TTL GC, and combined runner."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

HUB_ROOT = Path(__file__).resolve().parent.parent
if str(HUB_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(HUB_ROOT / "scripts"))
import _internal.nk_janitor as jan


def test_w55_janitor_restore_confinement_ttl_gc_and_combined_runner(tmp_path: Path) -> None:
    """[Wave-R5.5] restore_quarantine blocca Online/, gc_localappdata pulisce grant scaduti,
    platform_runner combina cleanup.
    """
    import platform_runner as pr
    from types import SimpleNamespace

    q_root = tmp_path / "q_online"
    qid = "batch_onl"
    pay_dir = q_root / qid / "payload"
    pay_dir.mkdir(parents=True)
    p_file = pay_dir / "0000_x.py"
    p_file.write_text("X = 1\n", encoding="utf-8")
    p_sha = hashlib.sha256(p_file.read_bytes()).hexdigest()
    onl_dst = tmp_path / "NK Proget" / "Online" / "Site" / "x.py"
    (q_root / qid / "restore_manifest.json").write_text(
        json.dumps(
            {"id": qid, "items": [{"src": str(onl_dst), "dst": str(p_file), "sha256": p_sha}]}
        ),
        encoding="utf-8",
    )
    rst_err = jan.restore_quarantine(qid, q_root)
    assert rst_err["passed"] is False and "Forbidden" in rst_err["error"]

    la_sim = tmp_path / "la_sim" / "nk_hub"
    (la_sim / "seals").mkdir(parents=True)
    (la_sim / "seals" / "keep.seal").write_text("ok", encoding="utf-8")
    (la_sim / "governance_hmac.key").write_bytes(b"k" * 32)
    (la_sim / "grants" / "prot_h123456").mkdir(parents=True)
    (la_sim / "grants" / "prot_h123456" / "exp.json").write_text(
        json.dumps({"expires_at": time.time() - 90000.0}), encoding="utf-8"
    )
    (la_sim / "grants" / "prot_h123456" / "live.json").write_text(
        json.dumps({"expires_at": time.time() + 3600.0}), encoding="utf-8"
    )
    (la_sim / "ledgers" / "orph_h123456").mkdir(parents=True)
    (la_sim / "ledgers" / "orph_h123456" / "l.jsonl").write_text("{}\n", encoding="utf-8")
    (la_sim / "queues" / "runn_h123456").mkdir(parents=True)
    (la_sim / "queues" / "runn_h123456" / "active_queue.json").write_text(
        json.dumps({"status": "RUNNING"}), encoding="utf-8"
    )
    old_t = time.time() - 10 * 86400.0
    os.utime(la_sim / "ledgers" / "orph_h123456" / "l.jsonl", (old_t, old_t))
    os.utime(la_sim / "ledgers" / "orph_h123456", (old_t, old_t))
    os.utime(la_sim / "queues" / "runn_h123456" / "active_queue.json", (old_t, old_t))
    os.utime(la_sim / "queues" / "runn_h123456", (old_t, old_t))

    gc_res = jan.gc_localappdata_nk_hub(
        local_appdata_root=la_sim,
        max_age_hours=24.0,
        dry_run=False,
        protected_repo_hashes={"prot_h123456"},
    )
    assert "grants/prot_h123456/exp.json" in gc_res["expired_grants_removed"]
    assert "ledgers/orph_h123456" in gc_res["orphan_state_dirs_removed"]
    assert (la_sim / "grants" / "prot_h123456" / "live.json").is_file()
    assert (la_sim / "queues" / "runn_h123456" / "active_queue.json").is_file()
    assert (la_sim / "seals" / "keep.seal").is_file() and (la_sim / "governance_hmac.key").is_file()

    seen: list[str] = []
    orig_iso, orig_cln = pr._run_pytest_isolated_cli, pr.run_cleanup_dev_servers_cli
    try:
        pr._run_pytest_isolated_cli = lambda _a: (seen.append("iso"), 0)[1]
        pr.run_cleanup_dev_servers_cli = lambda _a: (seen.append("cln"), 0)[1]
        rc_combo = pr._dispatch_submode_cli(
            SimpleNamespace(
                pytest_isolated=True, cleanup_dev_servers=True, lease_op=None, json=True
            )
        )
    finally:
        pr._run_pytest_isolated_cli, pr.run_cleanup_dev_servers_cli = orig_iso, orig_cln
    assert (rc_combo, seen) == (0, ["iso", "cln"])
