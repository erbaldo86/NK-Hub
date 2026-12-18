---
title: "Genome Index O(1) Tier-0"
version: "2.0.0-Unified"
tier: "Tier-0"
standard: "ASD-STE100"
---

# `00_GENOME_INDEX`: Router `O(1)` Tier-0 (`NK Hub` / `2.0.0-Unified`)

Questo indice guida il caricamento progressivo entro `950` token al Turno `0` su NTFS locale `C:\Antigravity\` (`NK Hub`, `ADR-0001..ADR-0044`).

## 1. Mappa Genoma (`nk_genome/`)

| ID | Tier | Artefatto Target | Ambito | Budget |
| :--- | :--- | :--- | :--- | :--- |
| GN-00 | T0 | `00_GENOME_INDEX.md` | Router `O(1)` | `<= 950` tok |
| GN-01 | T1 | [idea_canvas.md](idea_canvas.md) | Visione `NK Hub` e requisiti EARS | `<= 1.100` tok |
| GN-02 | T1 | [concept_map.md](concept_map.md) | Architettura C4 `2-Tier`, `3-Lane`, `S-OMEGA v2.0` | `<= 1.100` tok |
| GN-03 | T1 | [structural_tree.md](structural_tree.md) | Topologia `<= 600` (`_internal 800/1200`), `Grid-7` | `<= 1.100` tok |
| GN-04 | T1 | [implementation_plan.md](implementation_plan.md) | Baseline `NK Hub`, Schema `v4.3` e `ADR-0001..0044` | `<= 1.100` tok |
| GN-05 | T1 | [repo_map.md](repo_map.md) | Snapshot AST completo | `~2.000` tok (on-demand) |
| GN-06 | T0 | [nk_registry_manifest.json](nk_registry_manifest.json) | Facciata JSON per `shards/` (`6` skill, `23` script) | `<= 800` tok |
| GN-07 | T0 | [SKILL_INDEX.md](SKILL_INDEX.md) | Registro `6` skill `DOM-01..05` | `<= 800` tok |
| GN-08 | T1 | [PATCH_NOTES.md](PATCH_NOTES.md) | Registro cronologico `prepend-only` (`>= 5.0.0`) | on-demand |
| GN-09 | T0 | [DECISIONS.md](../DECISIONS.md) | Catena SHA-256 `ADR-0001`..`ADR-0044` (`epoch8`) | on-demand |

## 2. Shard Modulari (`Tier-2`, `1` per Task)

* [DOM-00](modules/DOM-00_BRIDGE_HOOKS_PLUGIN.md): Bridge root, `hooks.json` RO inline (`--ro-only`), `PostToolUse`, `4` agenti, `.agents/rules/`.
* [DOM-01](modules/DOM-01_GOV_ROUTING_2PC_ACS.md): `Single-Gate`, `3-Lane`, `R0..R4`, `nk_night_queue.py`, `Win32 2PC`, `S-OMEGA` (`9` tool), `ACS`.
* [DOM-02](modules/DOM-02_SPEC_ARCH_GT14.md): Specifiche `GT-14`, `Pentad Sovrana 4+1`, `Dual-Track ADR` MADR-Lite, `ast_guard_validator.py`.
* [DOM-03](modules/DOM-03_BUILD_HEAL_FORGE.md): Build `.staging/lanes/`, `run_ochiai_heal_step`, `_internal/platform_runner/` e `platform_runner.py`.
* [DOM-04](modules/DOM-04_AUDIT_DAST_RSI_ORACLE.md): Audit SAST `_internal 800/1200`, DAST, SBFL, `blind_verifier_panel` e `rsi_loop.py`.
* [DOM-05](modules/DOM-05_MEMORY_SCRIBE_SSOT.md): Capsula `handoff_capsule.json` (`<= 350` tok), `nk_janitor.py`, `nk_session_handoff.py` e SSOT.
* [DOM-06](modules/DOM-06_TESTS_LOCK_CI_SETUP.md): `Grid-7` Schema `v4.3` (`95` contratti, `<= 120s` Win / `<= 60s` Linux, single-run CI), runner NVMe CoW e setup.
* [Graphs](modules/SYSTEM_GRAPHS_DAG_DSM_RTM_HEATMAP.md): Grafo `DAG`, `DSM`, matrice `RTM` e heatmap.

## 3. Shard Dati (`shards/`), Config e Runtime (`nk_tracking/`)

* [DOM-00.json](shards/DOM-00.json) .. [DOM-06.json](shards/DOM-06.json): Bridge, `6` skill `DOM-01..05` e suite `tests/` (`0` staging).
* `configs/*`: [saturation_thresholds.json](configs/saturation_thresholds.json), [tensor_rsi_v3.json](configs/tensor_rsi/tensor_rsi_v3.json), [mission_eval_set.json](configs/tensor_rsi/mission_eval_set.json), [test_grid_manifest.json](configs/tensor_rsi/test_grid_manifest.json).
* [quality_baseline.json](../nk_tracking/quality_baseline.json) e [internal_integrity_index.json](../nk_tracking/internal_integrity_index.json): Schema `v4.3` (`95/95` contratti, `monkeypatch_density <= 0.45`) e indice `_internal/`.
* `3` Lock `SHA-256`: [oracle_lock.json](../nk_tracking/oracle_lock.json) (solo `tests/**`), [oracle_lock_holdout.json](../nk_tracking/oracle_lock_holdout.json) (`oracle_holdout`), [governance_lock.json](../nk_tracking/governance_lock.json) (`gov-manifest-v2` + EX-06 `gov-seal-v1`).

## 4. Caricamento Lazy `NK Hub` (`3-Tier`)

1. Leggi solo `00_GENOME_INDEX.md` prima di instradare il task.
2. Apri un solo file della `Pentad Sovrana 4+1` `Tier-1` e un solo shard `Tier-2`.
3. Interroga `_internal/` tramite `nk_registry_manifest.json` sotto `800` righe.
