---
title: "Genome Index O(1) Tier-0"
version: "1.0.0-Generation"
tier: "Tier-0"
standard: "ASD-STE100"
---

# `00_GENOME_INDEX`: Router `O(1)` Tier-0 (`v1.0.0-Generation`)

Questo indice guida il caricamento progressivo entro `950` token al Turno `0` (`NK-GEN-7.1.0-INDEX-AND-HARDENING`).

## 1. Mappa Genoma (`nk_genome/`)

| ID | Tier | Artefatto Target | Ambito | Budget |
| :--- | :--- | :--- | :--- | :--- |
| GN-00 | T0 | `00_GENOME_INDEX.md` | Router `O(1)` | `<= 950` tok |
| GN-01 | T1 | [idea_canvas.md](idea_canvas.md) | Visione `Generation` e requisiti EARS | `<= 1.100` tok |
| GN-02 | T1 | [concept_map.md](concept_map.md) | Architettura C4 `2-Tier`, `S-OMEGA v1.1` e `2PC` | `<= 1.100` tok |
| GN-03 | T1 | [structural_tree.md](structural_tree.md) | Topologia `27` `_internal/`, `Grid-7` e conteggi | `<= 1.100` tok |
| GN-04 | T1 | [implementation_plan.md](implementation_plan.md) | Piano `S-OMEGA v1.1`, `Wave 5` e `Wave 7.1` | `<= 1.100` tok |
| GN-05 | T1 | [repo_map.md](repo_map.md) | Snapshot AST completo | `~5.000` tok (on-demand) |
| GN-06 | T0 | [nk_registry_manifest.json](nk_registry_manifest.json) | Facciata JSON per `shards/` | `<= 800` tok |
| GN-07 | T0 | [SKILL_INDEX.md](SKILL_INDEX.md) | Registro `11` skill `DOM-01..05` | `<= 800` tok |
| GN-08 | T1 | [PATCH_NOTES.md](PATCH_NOTES.md) | Registro cronologico `prepend-only` (`>= 5.0.0`) | on-demand |

## 2. Shard Modulari (`Tier-2`, `1` per Task)

* [DOM-00](modules/DOM-00_BRIDGE_HOOKS_PLUGIN.md): Bridge root, `hooks.json`, `6/6` twin e plugin `nk-gate`.
* [DOM-01](modules/DOM-01_GOV_ROUTING_2PC_ACS.md): Routing `Single-Gate`, `Win32 2PC`, `S-OMEGA v1.1` e `ACS`.
* [DOM-02](modules/DOM-02_SPEC_ARCH_GT14.md): Specifiche `GT-14`, `Pentad Sovrana 4+1`, `ast_repo_mapper.py` e scaffolder.
* [DOM-03](modules/DOM-03_BUILD_HEAL_FORGE.md): Build `.staging/`, healing, `platform_runner_cache.py` e `platform_runner.py`.
* [DOM-04](modules/DOM-04_AUDIT_DAST_RSI_ORACLE.md): Audit SAST, DAST, SBFL, Oracolo e RSI.
* [DOM-05](modules/DOM-05_MEMORY_SCRIBE_SSOT.md): Memoria `3-Tier`, `Scribe` e SSOT.
* [DOM-06](modules/DOM-06_TESTS_LOCK_CI_SETUP.md): `Grid-7` (`76` contratti, `7/7 GREEN`), runner NVMe e CI.
* [Graphs](modules/SYSTEM_GRAPHS_DAG_DSM_RTM_HEATMAP.md): Grafo `DAG`, `DSM`, matrice `RTM` e heatmap.

## 3. Shard Dati (`shards/`), Config e Runtime (`nk_tracking/`)

* [DOM-00.json](shards/DOM-00.json) .. [DOM-06.json](shards/DOM-06.json): Bridge, `11` skill `DOM-01..05` e suite `tests/`.
* `configs/*`: [saturation_thresholds.json](configs/saturation_thresholds.json), [tensor_rsi_v3.json](configs/tensor_rsi/tensor_rsi_v3.json), [test_grid_manifest.json](configs/tensor_rsi/test_grid_manifest.json).
* [quality_baseline.json](../nk_tracking/quality_baseline.json) & [internal_integrity_index.json](../nk_tracking/internal_integrity_index.json): Baseline live e indice integrità `_internal/`.
* `4` Lock `SHA-256`: [oracle_lock.json](../nk_tracking/oracle_lock.json), [oracle_lock_holdout.json](../nk_tracking/oracle_lock_holdout.json), [governance_lock.json](../nk_tracking/governance_lock.json), [tensor_rsi_lock.json](../nk_tracking/tensor_rsi_lock.json).

## 4. Caricamento Lazy Generation (`3-Tier`)

1. Leggi solo `00_GENOME_INDEX.md` prima di instradare il task.
2. Apri un solo file della `Pentad Sovrana 4+1` `Tier-1` e un solo shard `Tier-2`.
3. Interroga il registro via `nk_registry_indexer.py --lookup` su `_internal/` e leggi sotto `800` righe.
