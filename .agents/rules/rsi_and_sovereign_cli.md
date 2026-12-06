---
trigger: model_decision
description: "CLI sovrane S-OMEGA v2.0, RSI e 2PC."
---

# CLI Sovrane (`S-OMEGA v2.0`)

> **Ambito:** `NK_Hub/scripts/` (`python -B -u`) per `2PC`, `RSI`, `R0..R4`.

## 1. MCP, Hub e `R0..R4`
* **MCP:** `python -I -S -B -u NK_Hub/scripts/nk_sovereign_mcp.py --repo-root NK_Hub`.
* **Hub:** `nk_mission_hub.py --action <validate|dispatch|record|stall-check|emit-workflow|factory-spec> --json`.
* **Regimi:** `select_execution_regime` (`regime_selector.py`) separa `/swarm` (`R3`) e `/teamwork` (`R4` `[skip-interview]`).

## 2. Lane, `2PC`, Handoff e QBM
* **Lane:** `tensor_rsi.py --step <lane-register|lane-claim|lane-authorize-child|lane-release|lane-list> --lane-id <id>`.
* **2PC:** `win32_2pc_engine.py --consolidate-sublanes --merge-only --parent-lane <id>` (`--commit-train`, `--broker-promote-stdin`).
* **Handoff:** `nk_session_handoff.py --serialize --conversation-id <id> --json`.
* **QBM:** `quality_baseline_manager.py check --check-only --live --with-coverage --overlay-staging`.
* **O(1):** `nk_registry_indexer.py --sync-staging --lane-id <id> --verify`.
