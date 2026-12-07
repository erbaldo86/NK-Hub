# DOM-03: Build, Fast-Healing, Runtime e Instruction Forge (`v1.0.0-Generation`)

## 1. Perimetro e Asset `DOM-03` (`NK-GEN-9.2.0-CLEAN-CHECKPOINT`)

Il dominio `DOM-03` gestisce sviluppo in `.staging/lanes/<lane_id>/`, regole `L1`, runtime Windows e Fast-Healing.
Solo `DOM-01 Orchestrator-Direct` delega media o built-in; `NK-Builder-Agent` opera confinato in `.staging/lanes/<lane_id>/` (`batch <= 3`).

| ID | Asset `DOM-03` | Tipo | Ruolo Operativo |
| :--- | :--- | :--- | :--- |
| `C-01` | `NK-Agent-Instruction-Forge` | Skill (`[2]`) | Costruisce regole e skill STE100 compatte (`.agents/` `62.1 KB`) |
| `C-02` | `NK-Python-Async-Builder` | Skill (`[3]`) | Backend Python async, Pydantic `v2` strict, SQLite WAL e Fast-Healing |
| `C-03` | `NK-Delta-Architect` | Skill (`[4]`) | Modifiche incrementali full-stack, React, Tailwind e `generative_ui` |
| `C-04` | `NK-Builder-Agent` | Agente Nativo | Esegue codice e test in `.staging/lanes/<lane_id>/` via `platform_runner.py` |

## 2. Topologia Aciclica (`C_k = 0`), Bonifica AST e Split `<= 350` LOC

I `483` moduli Python (`40` top-level `scripts/` e `_internal/*.py <= 350` LOC) rispettano `QD-INTERNAL-MAX-LOC` non opt-in:

1. **Estrazione DTO `L0`:** `RSIDefectVector`, `RSIIterationRecord`, `RSISessionReport` e `OchiaiDiagnosticPayload` vivono in `scripts/schemas/nk_ipc_contracts.py`.
2. **Consolidamento `nk_common`:** `chain_anchor.py`, `session_grant_validation.py`, `commit_train_io.py`, `report_signing.py`, `facade_boot.py`, `win32_mutex.py` e `paths.py`.
3. **Zero archi retrogradi:** Ogni import ascendente verso `rsi_convergence_engine.py` resta vietato garantendo `scc_cycle_count = 0`.
4. **Confinamento Sibling NVMe:** `platform_runner_cache.py`, `isolated_test_runner.py`, `isolated_test_env.py` e `nvme_base_cache.py` isolano cache e `TEMP`/`TMP`.

## 3. Moduli Runtime e Auto-Healing (`DOM-03`)

| ID | Modulo Python (`scripts/`) | Simboli Chiave | Garanzia Operativa |
| :--- | :--- | :--- | :--- |
| `W-01` | `scripts/auto_heal_pipeline.py` | `AutoHealPipeline`, `HealingCycleLog` | Ciclo Fast-Healing confinato in `.staging/lanes/` con rollback automatico |
| `W-02` | `scripts/healing_snapshot_rollback.py` | `HealingSnapshotManager`, `_atomic_write_bytes` | Snapshot e ripristino atomico multi-file |
| `W-03` | `scripts/builder_mutation_gate.py` | `SharedBaseNVMeWorkerPool`, `value_matrix.py` | Timer `t_mut0` post-pool, blocco `PASS` su `0` mutanti, moduli `<= 350` LOC |
| `W-04` | `scripts/platform_runner.py` | `safe_subprocess_run`, `platform_runner_cache.py` | Processi `-B -u`, cache NVMe `platform_runner_cache.py`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` |
| `W-05` | `scripts/deterministic_api_cache.py` | `DeterministicApiCache`, `api_cache_helpers` | Cache SQLite WAL persistente su NVMe con retry backoff e `--scope` |
| `W-06` | `scripts/safe_cleanup_dev_servers.py` | `scan_listening_port_range`, `--lease-op` | Libera porte orfane in `NK Proget/Locale/` ignorando `Online/` |
| `W-07` | `scripts/async_heartbeat_signaler.py` | `AsyncHeartbeatSignaler` | Segnalatore heartbeat asincrono per task lunghi |
| `W-08` | `scripts/test_grid_selector.py` | `select_grid_targets`, `audit_grid_caps` | Selettore TIA `Grid-7` e audit `91` contratti (`7/7 GREEN`) |
| `W-09` | `scripts/test_grid_gardener.py` | `_evaluate_grid_rows`, `build_grid_kill_matrix` | Governatore `3-Zone` e `Kill-Matrix` proposal-only su `Grid-7` |

Tutti gli shard di dominio e flag CLI sono indicizzati in [DOM-03.json](../shards/DOM-03.json) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
