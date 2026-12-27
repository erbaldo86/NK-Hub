---
title: "Genome Index O(1) Tier-0"
version: "2.0.5-CodeShape-v3.1-Closure"
tier: "Tier-0"
standard: "ASD-STE100"
---

# `00_GENOME_INDEX`: Router `O(1)` (`NK Hub` / `1.0.0-Generation`)

Caricamento progressivo `<= 950` tok su NTFS `C:\Antigravity\` (`ADR-0001..ADR-0068`, `NK-CodeShape-v3.1`).

## 1. Mappa Genoma (`nk_genome/` & Root Indexes)

| ID | T | Artefatto | Ambito | Budget |
| :--- | :--- | :--- | :--- | :--- |
| GN-00 | T0 | `00_GENOME_INDEX.md` | Router `O(1)` | `<= 950` tok |
| GN-01 | T1 | [idea_canvas.md](idea_canvas.md) | Visione e EARS | `<= 1.100` tok |
| GN-02 | T1 | [concept_map.md](concept_map.md) | C4, `3-Lane`, `5` wf | `<= 1.100` tok |
| GN-03 | T1 | [structural_tree.md](structural_tree.md) | `317` moduli, `Grid-7` | `<= 1.100` tok |
| GN-04 | T1 | [implementation_plan.md](implementation_plan.md) | `NK-CodeShape-v3.1`, `ADR-0067` | `<= 1.100` tok |
| GN-05 | T1 | [repo_map.md](repo_map.md) | Snapshot AST | on-demand |
| GN-06 | T0 | [nk_registry_manifest.json](nk_registry_manifest.json) | `6` skill, `23` script | `<= 800` tok |
| GN-07 | T0 | [SKILL_INDEX.md](SKILL_INDEX.md) | Registro `DOM-01..05` | `<= 800` tok |
| GN-08 | T0 | [MODULE_INDEX.md](../MODULE_INDEX.md) | `317` moduli, `23` pkg, DAG `L0..L3` | on-demand |
| GN-09 | T0 | [ADR_ACTIVE_INDEX.md](../ADR_ACTIVE_INDEX.md) | Indice compatto `< 8 KB` (`68` ADR) | `<= 1.800` tok |
| GN-10 | T0 | [DECISIONS.md](../DECISIONS.md) | `ADR-0001..0068` `64-hex` (append-only) | on-demand |

## 2. Shard Modulari (`Tier-2`)

* [DOM-00](modules/DOM-00_BRIDGE_HOOKS_PLUGIN.md): Bridge, `hooks.json` RO, `4` agenti, regole.
* [DOM-01](modules/DOM-01_GOV_ROUTING_2PC_ACS.md): `3-Lane`, `nk_night_queue.py`, `2PC`, `EX-06`, `NK_Cabina v3.0`.
* [DOM-02](modules/DOM-02_SPEC_ARCH_GT14.md): `GT-14`, `Pentad 4+1`, `ADR` MADR-Lite, `ast_guard_validator.py`.
* [DOM-03](modules/DOM-03_BUILD_HEAL_FORGE.md): `.staging/lanes/`, `Write-Lite`, `platform_runner.py`.
* [DOM-04](modules/DOM-04_AUDIT_DAST_RSI_ORACLE.md): `/validate` (`nk_verify_engine.py`), `opengrep`, `rsi_loop.py`.
* [DOM-05](modules/DOM-05_MEMORY_SCRIBE_SSOT.md): Handoff, `nk_janitor.py`, `nk_session_handoff.py`, SSOT.
* [DOM-06](modules/DOM-06_TESTS_LOCK_CI_SETUP.md): `Grid-7` (`1.263` test, Schema `5.0`, `clean-room-install`).
* [Graphs](modules/SYSTEM_GRAPHS_DAG_DSM_RTM_HEATMAP.md): `DAG` `L0..L3`, `DSM`, `RTM`, heatmap.

## 3. Shard (`shards/`), Config e Runtime

* [DOM-00.json](shards/DOM-00.json) .. [DOM-06.json](shards/DOM-06.json): Bridge, `6` skill, `tests/`.
* [saturation_thresholds.json](configs/saturation_thresholds.json), [tensor_rsi_v3.json](configs/tensor_rsi/tensor_rsi_v3.json), [mission_eval_set.json](configs/tensor_rsi/mission_eval_set.json), [test_grid_manifest.json](configs/tensor_rsi/test_grid_manifest.json).
* [quality_baseline.json](../nk_tracking/quality_baseline.json), [internal_integrity_index.json](../nk_tracking/internal_integrity_index.json) (`321` file, `0` drift), [arch_baseline.json](../nk_tracking/arch_baseline.json).
* Lock `SHA-256`: [oracle_lock.json](../nk_tracking/oracle_lock.json), [oracle_lock_holdout.json](../nk_tracking/oracle_lock_holdout.json), [governance_lock.json](../nk_tracking/governance_lock.json) (`gov-manifest-v2` + `gov-seal-v1`).

## 4. Lazy Load (`3-Tier`)

1. Leggi `00_GENOME_INDEX.md` al Turno `0`.
2. Consulta [MODULE_INDEX.md](../MODULE_INDEX.md) e [ADR_ACTIVE_INDEX.md](../ADR_ACTIVE_INDEX.md) per lookup `O(1)`.
3. Interroga `_internal/` via `nk_registry_manifest.json` (`NK-CodeShape-v3.1`: `<= 750 L / 42 KB`).
