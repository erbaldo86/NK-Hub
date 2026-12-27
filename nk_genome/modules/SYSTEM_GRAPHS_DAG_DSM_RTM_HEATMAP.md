# Architettura Sistemica: DSM, DAG di Kahn, Heatmap e RTM (`1.0.0-Generation`)

## 1. Matrice DSM Aciclica (`0` SCC Cross-Package)

`NK Hub` (`1.0.0-Generation`, `ADR-0064..0068`) mantiene `0` SCC su `23` pacchetti `_internal/` e `317` moduli produzione non-`__init__`.
I contratti `L0` risiedono in `scripts/schemas/` (`nk_ipc_contracts.py`, `test_grid_contracts.py`). Le fondazioni condivise vivono in `scripts/_internal/nk_common/`.
La baseline Schema `5.0` (`80%/75%` diff-cov, `100%` pass) risiede in [quality_baseline.json](../../nk_tracking/quality_baseline.json).

* **Envelope `NK-CodeShape-v3.1`:** `<= 750` righe `ruff(100)`, `<= 42` KB (soft `450` SLOC), `CogC <= 15`, `CC <= 10/15`, `Nest <= 4`, `Params <= 6/8`.
* **Inventario Reale:** `22` script top-level, `2` foglie `L0` (`23` indicizzati in [nk_registry_manifest.json](../nk_registry_manifest.json)) e `321` file in `internal_integrity_index.json`.
* **Enforcement `ADR-0066/0067`:** `186/186` coppie ascendenti `_internal.*` bloccate via `forbid_layer_dep`.

## 2. DAG Topologico a `4` Layer (`ADR-0066` / `ADR-0067`)

```mermaid
flowchart TD
    L0["L0 Core: nk_common, adr_engine, schemas"]
    L1["L1 Gov: nk_hook_gate, ast_guard_validator, nk_transcript_tools, platform_runner, sbfl, scaffolder, mapper, cleanup, healing"]
    L2["L2 Verify: nk_verify_engine, dast_sandbox_runner, builder_mutation_gate, rsi_convergence_engine, quality_baseline_manager, tensor_rsi"]
    L3["L3 Orch: win32_2pc_engine, memory_3tier_engine, nk_night_queue, nk_session_handoff, nk_session_bootstrap, nk_janitor"]
    L0 --> L1
    L1 --> L2
    L2 --> L3
```

| Layer | Pacchetti `_internal/` e Facciate | Vincolo Aciclico |
| :--- | :--- | :--- |
| `L0` (`2` pkg) | `nk_common` (`code_shape.py`, `governance_seal.py`, `oracle_lock.py`), `adr_engine`, `scripts/schemas/` | Zero import verso `L1..L3` |
| `L1` (`9` pkg) | `nk_hook_gate` (`PreToolUse`/`PostToolUse`, `worker_fence_*`), `ast_guard_validator`, `ast_repo_mapper`, `nk_transcript_tools`, `external_project_scaffolder`, `safe_cleanup_dev_servers`, `platform_runner`, `sbfl_pytest_bridge`, `healing_snapshot_rollback` | Dipende solo da `L0` |
| `L2` (`6` pkg) | `nk_verify_engine` (`/validate`), `dast_sandbox_runner`, `builder_mutation_gate`, `rsi_convergence_engine`, `quality_baseline_manager`, `tensor_rsi` | Dipende solo da `L0..L1` |
| `L3` (`6` pkg) | `win32_2pc_engine`, `memory_3tier_engine`, `nk_night_queue`, `nk_session_handoff`, `nk_session_bootstrap`, `nk_janitor` | Verifica e orchestrazione finale |

## 3. Heatmap Architetturale `NK Hub` (`1.0.0-Generation`)

| ID | Area | Architettura Corrente | Beneficio Chiave |
| :--- | :--- | :--- | :--- |
| `HM-01` | Plugin `nk-gate` | `hooks.json` (`PreToolUse` `write-gate` + `PostToolUse` advisory), MCP disabilitato, `4/4` agenti Single-SSOT | Minimo overhead `-I -S` |
| `HM-02` | Costituzione `.agents/` | `LeanCore v5.1`, `[RULE-PLAIN-IT]`, `[RULE-CODE-SHAPE]`, `6` skill, `4` agenti, `33` file extra sigillati | Coerenza SSOT |
| `HM-03` | `nk_genome/` e `ADR` | `00_GENOME_INDEX.md <= 950` tok, `7` shard `<= 4.700` B, `DECISIONS.md` (`ADR-0001..0068`) | Lookup `O(1)` |
| `HM-04` | `NK-CodeShape-v3.1` | `code_shape_policy.json`, `ruff_nk_v3.toml` (`py312`), `arch_baseline.json` ratchet, Role Bands `app-repo` | Zero golfing |
| `HM-05` | DAG `4-Layer` | `23` pacchetti `_internal/`, `317` moduli produzione `# [ROLE]` + docstring + `__all__`, `0` SCC | Zero cicli |
| `HM-06` | `nk_verify_engine` & `ADR-2` | `/validate` clean-room `SARIF 2.1.0`, `MAX_VALIDATE_ROUNDS = 3`, `IN_SCOPE` / `PRE_EXISTING_DEFERRED` | Anti-deriva |
| `HM-07` | Test & Baseline `5.0` | `89` file `test_*.py` top-level, `pytest` diretto su NTFS locale, Diff-Coverage `80%/75%`, `pinned_subset` | Feedback rapido |
| `HM-08` | Isolamento & 2PC | `worker-fence/v1`, `preswap_adr_gate.py`, `NK Proget/Online/` RO, `install.ps1` / `install.sh` LF | Sicurezza fail-closed |

## 4. Matrice RTM `GT-14`

| ID | Attore | Dominio | Permessi | Ruolo |
| :--- | :--- | :--- | :--- | :--- |
| `R-01` | Orchestrator-Direct | DOM-01 | Lettura e CLI | Instrada workflow, `2PC`, `ADR` e gate `ADR-2` |
| `R-02` | NK-Specifier-Agent | DOM-02 | Staging no-CLI, no-MCP | Discovery, `Pentad 4+1`, Role Bands e `ADR` |
| `R-03` | NK-Builder-Agent | DOM-03 | Staging no-MCP | Implementa codice `NK-CodeShape-v3.1` e test NTFS |
| `R-04` | NK-RSI-Auditor | DOM-04 | RO no-MCP | Audit `/validate`, SAST, DAST, SBFL, `6` Gate |
| `R-05` | NK-Scribe-Agent | DOM-05 | Staging no-MCP | Memoria `3-Tier`, `PATCH_NOTES`, Schema `5.0` e SSOT |
| `R-06` | Built-In browser research image | Trasversale | Sandbox nativa | Delegati solo da `DOM-01` |

Puntatori: [00_GENOME_INDEX.md](../00_GENOME_INDEX.md), [MODULE_INDEX.md](../../MODULE_INDEX.md) e [repo_map.md](../repo_map.md).
