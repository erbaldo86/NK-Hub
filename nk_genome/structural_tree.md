---
title: "Structural Tree: NK Hub Generation"
version: "1.0.0-Generation"
tier: "Tier-1"
profile: "generation"
standard: "ASD-STE100"
---

# `Structural Tree`: Topologia `3-Tier` e Moduli `Grid-7` (`v1.0.0-Generation`)

## 1. Perimetro Strutturale `NK_Hub`

Il sistema separa `.agents/`, `nk_genome/`, `scripts/` e le corsie parallele `.staging/lanes/<lane_id>/`.
La baseline live di test, timing e copertura risiede in [quality_baseline.json](../nk_tracking/quality_baseline.json).

| ID | Cartella Canonica | Ruolo Strutturale | Riferimento |
| :--- | :--- | :--- | :--- |
| DIR-01 | `Antigravity/.agents/` | Bridge zero-discovery verso `NK_Hub` | `AGENTS.md`, `plugins.json`, `skills.json` |
| DIR-02 | `NK_Hub/.agents/` | Costituzione, `11` skill JIT, `6` agenti, `nk-gate v4` | `AGENTS.md`, `plugins/nk-gate/hooks.json` |
| DIR-03 | `NK_Hub/nk_genome/` | Genoma `3-Tier`: indice, `Pentad 4+1`, `PATCH_NOTES.md`, `shards/` | `00_GENOME_INDEX.md`, `PATCH_NOTES.md` |
| DIR-04 | `NK_Hub/nk_genome/modules/` | `8` moduli `DOM-00..06` e grafi `DAG/DSM/RTM` | `DOM-06_TESTS_LOCK_CI_SETUP.md`, `SYSTEM_GRAPHS_DAG_DSM_RTM_HEATMAP.md` |
| DIR-05 | `NK_Hub/scripts/` | Facciate CLI, `_internal/` (`<= 350` LOC), `6` `schemas/` | `tensor_rsi.py`, `test_grid_selector.py`, `_internal/` |
| DIR-06 | `NK_Hub/tests/` | Suite `Grid-7`: `18` file (`G0..G6`), `70` contratti | `tests/conftest.py`, `tests/test_g0_p0_fast.py` |
| DIR-07 | `NK_Hub/nk_tracking/` | Telemetria RSI, baseline `v2`, `4` lock `SHA-256` | `quality_baseline.json`, `tensor_rsi_lock.json` |
| DIR-08 | `NK_Hub/.staging/` | Area isolata `2PC` e corsie `.staging/lanes/<lane_id>/` | `scripts/win32_2pc_engine.py` |
| DIR-09 | `NK_Hub/nk_docs_and_setup/` | Guide utente, workspace e installer `7` profili | `00_MAPPA_LIBRERIA_NK.md`, `README.md` |

## 2. Albero Canonico Multi-Radice e Chiavi Esterne (`NK-GEN-5.1.0-STRESS-HARDENING`)

```text
Root Padre (es. Il mio Drive/)
+-- NK Proget/
|   +-- Locale/<Nome>/ [App utente sviluppate in .staging/ + 2PC]
|   +-- Online/<Nome>/ [Mirror rilascio RO bloccato da nk-gate v4 e 2PC]
+-- %LOCALAPPDATA%/nk_hub/
|   +-- journal_v3_hmac.key [Chiave HMAC-SHA256 esterna per Journal v3]
|   +-- commit_train_hmac.key, governance_nonces.json [Chiave Train e anti-replay]
+-- Antigravity/
    +-- .agents/ [AGENTS.md, plugins.json, skills.json]
    +-- NK_External_Projects/<Nome>/ [Percorso compatibile legacy]
    +-- NK_Hub/ [NK Hub Generation v1.0.0-Generation]
        +-- .agents/ [AGENTS.md, rules/, 6 agents/, 11 skills/, plugins/nk-gate/]
        +-- .staging/
        |   +-- lanes/<lane_id>/ [Corsie parallele isolate per swarm multi-agente]
        +-- nk_genome/
        |   +-- plans/<lane_id>.md
        |   +-- 00_GENOME_INDEX.md, Pentad 4+1, PATCH_NOTES.md, configs/tensor_rsi/test_grid_manifest.json, shards/, modules/
        +-- scripts/
        |   +-- schemas/ [6 foglie L0 strict + __init__.py]
        |   +-- _internal/ [Sottopacchetti aciclici <= 350 LOC, nk_common/*, 0 cicli Tarjan]
        |   +-- [Facciate CLI top-level incluse tensor_rsi.py e test_grid_selector.py]
        +-- tests/ [conftest.py, evals/, test_g0_p0_fast.py, test_g0..g6_fast.py, test_g0..g6_integration.py, stress/test_g1,g4,g5_stress.py]
        +-- nk_tracking/
            +-- quality_baseline.json, oracle_lock.json, oracle_lock_holdout.json
            +-- governance_lock.json, tensor_rsi_lock.json, tensor_sessions/
            +-- commit_train/, oracle_holdout/, memory_3tier/, anchor/, manifests/, sessions/
```

## 3. Regole di Igiene Workspace

1. **Separazione App:** Le nuove app risiedono in `NK Proget/Locale/<Nome>/` (`compat NK_External_Projects/`). `NK Proget/Online/` resta in sola lettura.
2. **Corsie Isolate e Piani:** Ogni builder opera nella propria corsia `.staging/lanes/<lane_id>/` e aggiorna `nk_genome/plans/<lane_id>.md`.
3. **Runner NVMe Isolato (`worker_budget <= 12`):** Ogni esecuzione `pytest` usa `--pytest-isolated` su `%TEMP%` con `nvme_base_cache.py` e `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.
4. **Topologia `Grid-7` e Chiave Esterna:** I `18` file `Grid-7` coprono `70` contratti in `test_grid_manifest.json` (`quality_baseline.json` per metriche live). `%LOCALAPPDATA%/nk_hub/journal_v3_hmac.key` firma `Journal v3`.
5. **Refreeze `L1` e Ritiro Atomico:** `lock_refreeze.py` aggiorna in `L1` i `3` lock non-holdout. Le rimozioni usano `.deleted_files.json` e [oracle_lock.json](../nk_tracking/oracle_lock.json).
6. **Consolidamento `nk_common` (`<= 350` LOC):** `facade_boot.py`, `win32_mutex.py`, `api_cache_helpers.py` e `paths.py` unificano i helper senza moduli orfani.
