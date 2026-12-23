---
title: "Genome Index O(1) Tier-0"
version: "2.0.4-Showcase-And-Docs-Sync"
tier: "Tier-0"
standard: "ASD-STE100"
---

# `00_GENOME_INDEX`: Router `O(1)` (`NK Hub` / `1.0.0-Generation`)

Caricamento progressivo `<= 950` tok su NTFS `C:\Antigravity\` (`ADR-0001..ADR-0062`).

## 1. Mappa Genoma (`nk_genome/`)

| ID | T | Artefatto | Ambito | Budget |
| :--- | :--- | :--- | :--- | :--- |
| GN-00 | T0 | `00_GENOME_INDEX.md` | Router `O(1)` | `<= 950` tok |
| GN-01 | T1 | [idea_canvas.md](idea_canvas.md) | Visione e EARS | `<= 1.100` tok |
| GN-02 | T1 | [concept_map.md](concept_map.md) | C4, `3-Lane`, `5` wf | `<= 1.100` tok |
| GN-03 | T1 | [structural_tree.md](structural_tree.md) | `229` `.py`, `Grid-7` | `<= 1.100` tok |
| GN-04 | T1 | [implementation_plan.md](implementation_plan.md) | `2.0.4`, `v4.3`, `ADR-0057` | `<= 1.100` tok |
| GN-05 | T1 | [repo_map.md](repo_map.md) | Snapshot AST | on-demand |
| GN-06 | T0 | [nk_registry_manifest.json](nk_registry_manifest.json) | `6` skill, `22` script | `<= 800` tok |
| GN-07 | T0 | [SKILL_INDEX.md](SKILL_INDEX.md) | Registro `DOM-01..05` | `<= 800` tok |
| GN-08 | T1 | [PATCH_NOTES.md](PATCH_NOTES.md) | Changelog `10.1.0..2.0.4` | on-demand |
| GN-09 | T0 | [DECISIONS.md](../DECISIONS.md) | `ADR-0001..0062` `64-hex` | on-demand |

## 2. Shard Modulari (`Tier-2`)

* [DOM-00](modules/DOM-00_BRIDGE_HOOKS_PLUGIN.md): Bridge, `hooks.json` RO, `4` agenti, regole.
* [DOM-01](modules/DOM-01_GOV_ROUTING_2PC_ACS.md): `3-Lane`, `nk_night_queue.py`, `2PC`, `9` MCP, `NK_Cabina v3.0`.
* [DOM-02](modules/DOM-02_SPEC_ARCH_GT14.md): `GT-14`, `Pentad 4+1`, `ADR` MADR-Lite, `ast_guard_validator.py`.
* [DOM-03](modules/DOM-03_BUILD_HEAL_FORGE.md): `.staging/lanes/`, `Write-Lite`, `platform_runner.py`.
* [DOM-04](modules/DOM-04_AUDIT_DAST_RSI_ORACLE.md): `/validate` (`nk_verify_engine.py`), `opengrep v2.2.0`, `rsi_loop.py`.
* [DOM-05](modules/DOM-05_MEMORY_SCRIBE_SSOT.md): Handoff, `nk_janitor.py`, `nk_session_handoff.py`, SSOT.
* [DOM-06](modules/DOM-06_TESTS_LOCK_CI_SETUP.md): `Grid-7` `v4.3` (`1.208` test, `98` contr., `60/110/120s`).
* [Graphs](modules/SYSTEM_GRAPHS_DAG_DSM_RTM_HEATMAP.md): `DAG`, `DSM`, `RTM`, heatmap.

## 3. Shard (`shards/`), Config e Runtime

* [DOM-00.json](shards/DOM-00.json) .. [DOM-06.json](shards/DOM-06.json): Bridge, `6` skill, `tests/`.
* [saturation_thresholds.json](configs/saturation_thresholds.json), [tensor_rsi_v3.json](configs/tensor_rsi/tensor_rsi_v3.json), [mission_eval_set.json](configs/tensor_rsi/mission_eval_set.json), [test_grid_manifest.json](configs/tensor_rsi/test_grid_manifest.json).
* [quality_baseline.json](../nk_tracking/quality_baseline.json), [internal_integrity_index.json](../nk_tracking/internal_integrity_index.json) (`v4.3`, `density <= 0.45`).
* Lock `SHA-256`: [oracle_lock.json](../nk_tracking/oracle_lock.json), [oracle_lock_holdout.json](../nk_tracking/oracle_lock_holdout.json), [governance_lock.json](../nk_tracking/governance_lock.json).

## 4. Lazy Load (`3-Tier`)

1. Leggi `00_GENOME_INDEX.md` al Turno `0`.
2. Apri un file `Pentad` e uno shard `Tier-2`.
3. Interroga `_internal/` via `nk_registry_manifest.json` (`800/1200` LOC).
