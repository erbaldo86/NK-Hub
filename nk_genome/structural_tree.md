---
title: "Structural Tree: NK Hub Generation"
version: "1.0.0-Generation"
tier: "Tier-1"
profile: "generation"
standard: "ASD-STE100"
---

# `Structural Tree`: Topologia `3-Tier`, Split `<= 350` LOC e `Grid-7`

## 1. Perimetro Strutturale `NK_Hub` (`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`)

Il sistema separa `.agents/` (`-22.37%`), `nk_genome/`, `scripts/` (`<= 350` LOC) e corsie `.staging/lanes/<lane_id>/`.
La baseline live di test, timing e copertura risiede in [quality_baseline.json](../nk_tracking/quality_baseline.json).

| ID | Cartella Canonica | Ruolo Strutturale | Riferimento |
| :--- | :--- | :--- | :--- |
| DIR-01 | `Antigravity/.agents/` | Bridge zero-discovery verso `NK_Hub` | `AGENTS.md`, `plugins.json`, `skills.json` |
| DIR-02 | `NK_Hub/.agents/` | Costituzione, `11` skill JIT, `6` agenti (`6/6` twin), `nk-gate` | `AGENTS.md`, `plugins/nk-gate/hooks.json` |
| DIR-03 | `NK_Hub/nk_genome/` | Genoma `3-Tier`: indice, `Pentad 4+1`, `PATCH_NOTES.md`, `shards/` | `00_GENOME_INDEX.md`, `PATCH_NOTES.md` |
| DIR-04 | `NK_Hub/nk_genome/modules/` | `8` moduli `DOM-00..06` e grafi `DAG/DSM/RTM` | `DOM-06_TESTS_LOCK_CI_SETUP.md`, `SYSTEM_GRAPHS_DAG_DSM_RTM_HEATMAP.md` |
| DIR-05 | `NK_Hub/scripts/` | `32` facciate CLI, `7` `schemas/`, `_internal/` (`<= 350` LOC) | `nk_sovereign_mcp.py`, `test_grid_selector.py`, `_internal/` |
| DIR-06 | `NK_Hub/tests/` | Suite `Grid-7`: `18` file (`G0..G6`), `76` contratti (`7/7 GREEN`) | `tests/conftest.py`, `tests/test_g0_p0_fast.py` |
| DIR-07 | `NK_Hub/nk_tracking/` | Telemetria RSI, baseline, quadruplo lock e `archive/` | `quality_baseline.json`, `archive/PATCH_NOTES_PRE_5_0_0.md` |
| DIR-08 | `NK_Hub/.staging/` | Area `2PC` e corsie `.staging/lanes/<lane_id>/` | `scripts/win32_2pc_engine.py` |
| DIR-09 | `NK_Hub/nk_docs_and_setup/` | Guide utente, workspace e installer `7` profili | `00_MAPPA_LIBRERIA_NK.md`, `README.md` |

## 2. Albero Canonico Multi-Radice e Nuovi Split `_internal/`

```text
Root Padre (es. Il mio Drive/)
+-- NK Proget/
|   +-- Locale/<Nome>/ [App utente sviluppate in .staging/ + 2PC]
|   +-- Online/<Nome>/ [Mirror rilascio RO bloccato da nk-gate e 2PC]
+-- %LOCALAPPDATA%/nk_hub/
|   +-- journal_v3_hmac.key, report_signing_hmac.key, session_grant_hmac.key
|   +-- commit_train_hmac.key, governance_nonces.json, ledgers/
+-- Antigravity/
    +-- .agents/ [AGENTS.md, plugins.json, skills.json]
    +-- NK_Hub/ [v1.0.0-Generation / NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT]
        +-- .agents/ [AGENTS.md, 6 agents/, 11 skills/, plugins/nk-gate/ 6/6 twin]
        +-- .staging/lanes/<lane_id>/
        +-- nk_genome/ [00_GENOME_INDEX.md, Pentad 4+1, PATCH_NOTES.md, shards/, modules/]
        +-- scripts/
        |   +-- schemas/ [7 foglie L0 strict: dual_ledgers*, handoff, nk_catalog, nk_ipc, nk_sovereign, test_grid]
        |   +-- _internal/ [<= 350 LOC, 0 cicli Tarjan]
        |       +-- nk_common/ [chain_anchor.py, session_grant_validation.py, commit_train_io.py, ...]
        |       +-- nk_sovereign_mcp/ [handlers_schema.py, win32_job.py, broker_proofs.py, ...]
        |       +-- win32_2pc_engine/ [ipc_fallback.py, tier_ast_closure.py, promoter_broker_helpers.py, ...]
        |       +-- nk_acs_fastguard/ [anchor_reader.py, z2_and_l0.py, ...]
        |       +-- vibe_sprint_router/ [domain_matcher.py, domain_matcher_helpers.py, ...]
        |       +-- nk_registry_indexer/ [shards.py, shards_helpers.py, lookup.py, lookup_helpers.py, ...]
        |       +-- nk_session_bootstrap/ [root_hygiene.py, root_hygiene_helpers.py, ...]
        |       +-- rsi_convergence_engine/ [cli.py, engine.py, benchmark_and_vibe.py, ...]
        +-- tests/ [18 file Grid-7 G0..G6, 76 contratti C-001..C-076]
        +-- nk_tracking/ [quality_baseline.json, 4 lock SHA-256, archive/PATCH_NOTES_PRE_5_0_0.md]
```

## 3. Regole di Igiene Workspace

1. **Separazione App e `.gitignore`:** Le nuove app vivono in `NK Proget/Locale/`. `.gitignore` esclude `nk_diagnostics/` e `nk_tracking/tensor_sessions/`.
2. **Corsie Isolate e Piani:** Ogni builder opera in `.staging/lanes/<lane_id>/` gestendo solo il proprio `nk_genome/plans/<lane_id>.md`.
3. **Runner NVMe Isolato:** Ogni test `pytest` usa `--pytest-isolated` su `%TEMP%` con `nvme_base_cache` e `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.
4. **Topologia `Grid-7` (`7/7 GREEN`):** I `18` file `Grid-7` coprono `76` contratti (`C-001..C-076`) con metriche live in [quality_baseline.json](../nk_tracking/quality_baseline.json).
5. **Archivio Storico & Refreeze `L1`:** `PATCH_NOTES_PRE_5_0_0.md` conserva le note pre-`5.0.0`. `lock_refreeze.py` aggiorna in `L1` i lock non-holdout.
