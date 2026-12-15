# DOM-03: Build, Fast-Healing, Runtime e Forge STE-100 (`v1.0.0-Generation`)

## 1. Perimetro e Asset `DOM-03` (`1.0.0-Generation`, `ADR-0025`)

Il dominio `DOM-03` gestisce sviluppo in `.staging/lanes/<lane_id>/`, UI Next.js/React, regole `L1`, runtime Windows e Fast-Healing.
Solo `DOM-01 Orchestrator-Direct` delega media o built-in; `NK-Builder-Agent` opera confinato in `.staging/lanes/<lane_id>/` (`batch <= 3`).

| ID | Asset `DOM-03` | Tipo | Ruolo Operativo |
| :--- | :--- | :--- | :--- |
| `C-01` | `NK-Python-Async-Builder` | Skill (`[1]`) | Backend Python async, Pydantic `v2`, SQLite WAL, UI Next.js, refactor chirurgico, Forge STE-100 e Fast-Healing |
| `C-02` | `NK-Builder-Agent` | Agente Nativo | Esegue codice, rules/skill STE100 e test in `.staging/lanes/<lane_id>/` via `platform_runner.py` |

## 2. Topologia Aciclica (`C_k = 0`) e Soglia `<= 600` LOC

I `203` file `.py` in `scripts/` rispettano `QD-INTERNAL-MAX-LOC` (`<= 600` LOC) e `scc_cycle_count = 0`:

1. **Estrazione DTO `L0`:** `RSIDefectVector`, `RSIIterationRecord`, `RSISessionReport` e `OchiaiDiagnosticPayload` vivono in `scripts/schemas/nk_ipc_contracts.py`.
2. **Consolidamento `nk_common`:** `command_ledger.py`, `session_grant_store.py`, `commit_train_store.py`, `nvme_storage_guards.py`, `paths.py` e `__init__.py`.
3. **Zero archi retrogradi:** Ogni import ascendente verso `rsi_convergence_engine.py` resta vietato garantendo `scc_cycle_count = 0`.
4. **Confinamento Sibling NVMe:** `_internal/platform_runner/`, `isolated_test_runner.py`, `pytest_parallel.py` e `nvme_base_cache.py` isolano cache e `TEMP`/`TMP`.

## 3. Moduli Runtime e Rollback (`DOM-03`)

| ID | Modulo Python (`scripts/`) | Simboli Chiave | Garanzia Operativa |
| :--- | :--- | :--- | :--- |
| `W-02` | `scripts/win32_2pc_engine.py --healing-snapshot` | `HealingSnapshotManager`, `_resolve_snapshot_candidate` | Snapshot e ripristino atomico multi-file ancorato a `repo_root` |
| `W-03` | `scripts/builder_mutation_gate.py` | `SharedBaseNVMeWorkerPool`, `value_matrix.py` | Timer `t_mut0` post-pool, blocco `PASS` su `0` mutanti |
| `W-04` | `scripts/platform_runner.py` | `safe_subprocess_run`, `_internal/platform_runner/` | Processi `-B -u`, cache NVMe isolata, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` |
| `W-06` | `scripts/platform_runner.py --cleanup-dev-servers` | `scan_listening_port_range`, `--lease-op` | Libera porte orfane in `NK Proget/Locale/` ignorando `Online/` |
| `W-08` | `scripts/platform_runner.py --grid-select` / `--check-grid-caps` | `select_grid_targets`, `audit_grid_caps` | Selettore TIA `Grid-7` e audit `95` contratti (`894` test su floor `>= 874` in `[120..1050]`, `7/7` cap `T2`) |
| `W-09` | `scripts/builder_mutation_gate.py --grid-gardener` | `_evaluate_grid_rows`, `build_grid_kill_matrix` | Governatore `3-Zone` e `Kill-Matrix` proposal-only su `Grid-7` |

Tutti gli shard di dominio e flag CLI sono indicizzati in [DOM-03.json](../shards/DOM-03.json) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
