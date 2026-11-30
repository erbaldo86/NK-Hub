---
title: "Structural Tree: NK Hub Generation"
version: "1.0.0-Generation"
tier: "Tier-1"
profile: "generation"
standard: "ASD-STE100"
---

# `Structural Tree`: Topologia `3-Tier`, `27` Moduli `_internal/` e `Grid-7`

## 1. Perimetro Strutturale `NK_Hub` (`Core ABI 1.0.0-Generation`)

Il sistema separa `.agents/` (`-22.37%`), `nk_genome/`, `scripts/` (`<= 350` LOC) e corsie `.staging/lanes/<lane_id>/`.
Supporta `8` profili (`neon`, `generation`, `carbon`, `carbon_gen`, `pro`, `flash`, `argon`, `standard`).
Metriche live di test, timing e copertura risiedono in [quality_baseline.json](../nk_tracking/quality_baseline.json).

| ID | Cartella | Conteggio Reale & Ruolo | Riferimento |
| :--- | :--- | :--- | :--- |
| DIR-01 | `../.agents/` | Bridge zero-discovery verso `NK_Hub` | `AGENTS.md`, `plugins.json`, `skills.json` |
| DIR-02 | `.agents/` | `11` skill JIT, `6` agenti (`6/6` twin), `nk-gate` | `AGENTS.md`, `hooks.json` |
| DIR-03 | `nk_genome/` | Indice `O(1)`, `Pentad 4+1`, `PATCH_NOTES`, `configs/*`, `shards/` | `00_GENOME_INDEX.md` |
| DIR-04 | `nk_genome/modules/` | `8` moduli `DOM-00..06` e grafi `DAG/DSM/RTM` | `DOM-06*`, `SYSTEM_GRAPHS*` |
| DIR-05 | `scripts/` | `32` CLI + `__init__.py`, `7` `schemas/` + `__init__.py`, `27` `_internal/` | `nk_sovereign_mcp.py`, `platform_runner_cache.py` |
| DIR-06 | `tests/` | `22` file (`18` suite `G0..G6` + `4` supporto), `76` contratti | `conftest.py`, `evals/skill_golden_eval_set.json` |
| DIR-07 | `nk_tracking/` | Telemetria, baseline, `4` lock `SHA-256`, indice `_internal/`, `archive/` | `internal_integrity_index.json` |
| DIR-08 | `.staging/` | Area `2PC` e corsie `.staging/lanes/<lane_id>/` | `win32_2pc_engine.py` |
| DIR-09 | `nk_docs_and_setup/` | `11` file (`00_MAPPA_LIBRERIA_NK`, `README*`, installer, `LICENSE`, ZIP) | `00_MAPPA_LIBRERIA_NK.md` |

## 2. Albero Canonico e `27` Pacchetti `_internal/`

```text
Root Padre/
+-- NK Proget/ [Locale/<Nome>/ (.staging/ + 2PC) | Online/<Nome>/ (RO)]
+-- %LOCALAPPDATA%/nk_hub/ [chiavi HMAC, governance_nonces.json, ledgers/]
+-- Antigravity/ [.agents/ bridge -> NK_Hub/ (Core ABI 1.0.0-Generation)]
    +-- .agents/ [AGENTS.md, 6 agents/, 11 skills/, plugins/nk-gate/ 6/6 twin]
    +-- .staging/lanes/<lane_id>/
    +-- nk_genome/ [00_GENOME_INDEX, Pentad 4+1, PATCH_NOTES, configs/, shards/, modules/]
    +-- scripts/ [32 CLI + __init__.py]
    |   +-- schemas/ [7 L0 + __init__.py: dual_ledgers*, handoff, nk_catalog, nk_ipc, nk_sovereign, test_grid]
    |   +-- _internal/ [__init__.py, platform_runner_cache.py, 27 pacchetti <= 350 LOC, 0 cicli Tarjan]
    |       +-- ast_guard_validator, ast_repo_mapper, auto_heal_pipeline, builder_mutation_gate
    |       +-- dast_sandbox_runner, external_project_scaffolder, healing_snapshot_rollback, memory_3tier_engine
    |       +-- nk_acs_fastguard, nk_common, nk_compliance_checker, nk_context_sentry, nk_hook_gate
    |       +-- nk_registry_indexer, nk_session_bootstrap, nk_session_handoff, nk_sovereign_mcp
    |       +-- nk_transcript_tools, oracle_evaluator_l3, preflight_health_check, quality_baseline_manager
    |       +-- rsi_convergence_engine, safe_cleanup_dev_servers, sbfl_pytest_bridge
    |       +-- tensor_rsi, vibe_sprint_router, win32_2pc_engine
    +-- tests/ [22 file: 18 suite G0..G6 (76 contratti) + __init__.py, conftest.py, stress/__init__.py, evals/]
    +-- nk_tracking/ [quality_baseline.json, 4 lock SHA-256, internal_integrity_index.json, archive/]
    +-- nk_docs_and_setup/ [11 file: manuali, mappa, guida, installer, workspace, LICENSE, root_bridge_AGENTS, ZIP]
```

## 3. Regole di Igiene Workspace

1. **Separazione App:** Nuove app in `NK Proget/Locale/`. `.gitignore` esclude `nk_diagnostics/` e `tensor_sessions/`.
2. **Corsie Isolate:** Ogni builder opera in `.staging/lanes/<lane_id>/` sul proprio `nk_genome/plans/<lane_id>.md`.
3. **Runner NVMe:** Ogni test `pytest` usa `--pytest-isolated` su `%TEMP%` con `nvme_base_cache` e `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.
4. **Topologia `Grid-7`:** `18` file suite (`22` totali) coprono `76` contratti. Valori live in [quality_baseline.json](../nk_tracking/quality_baseline.json).
5. **Archivio & Refreeze:** `nk_tracking/archive/` custodisce storico pre-`5.0.0` e brief archiviati. `lock_refreeze.py` aggiorna lock non-holdout.
