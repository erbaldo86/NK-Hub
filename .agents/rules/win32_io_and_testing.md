---
trigger: glob
globs: "**/*.py, **/tests/**"
description: "Regole I/O Windows, SQLite WAL, subprocessi e pytest NVMe."
---

# Regole Windows e Test NVMe (`S-OMEGA v2.0`)

> **Ambito:** I/O Windows, `G:\`, `1.0.0-Generation`, `[RULE-STE100]`, `.agents/AGENTS.md`.

## 1. I/O Windows (`[WinError 32]`, `0xC000013A`, SQLite WAL)
* Ferma server con `safe_cleanup_dev_servers.py --workspace-root "<root>" --lane-id <id> --lease-op <op>` o `manage_task(Action="kill", TaskId="<id>")`.
* `[RULE-WIN32-ISOLATED-PYTEST]`: Esegui `pytest` via `platform_runner.py --pytest-isolated` su NVMe, mai su `G:\`.
* Usa una sola connessione WAL via `deterministic_api_cache.py`.

## 2. Subprocessi, Batch e `4-Tier`
* Usa `-B -u`, `reconfigure_streams()`, `batch <= 3`, `WaitMsBeforeAsync <= 5000` e `schedule()` (`[RULE-REACTIVE-SILENCE]`).
* `TIER_A` salta Broker; `TIER_B` chiede `ACTIVE.json` e `6` prove RAM.
* `TIER_C` usa `TIER_ALL`, `9` prove RAM e `v2-bound:`; `TIER_REDLINE` resta bloccato.
* Applica `[RULE-EPISTEMIC-HONESTY]`, `[RULE-EVIDENCE]`, `[RULE-DATA-PROVENANCE]` e `[RULE-ORACLE-LOCK]`.
