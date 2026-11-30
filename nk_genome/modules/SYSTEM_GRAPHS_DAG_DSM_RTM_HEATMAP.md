# Architettura Sistemica: DSM, DAG di Kahn, Heatmap e RTM (`v1.0.0-Generation`)

## 1. Matrice DSM Aciclica (`scc_cycle_count == 0`)

`NK Hub Generation` (`v1.0.0-Generation`, `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`) mantiene il grafo Python aciclico (`scc_cycle_count == 0`).
I moduli condividono i contratti tramite `scripts/schemas/` (`7` foglie `L0`) e `scripts/_internal/nk_common/`.
Tutti i conteggi live di test e copertura risiedono in [quality_baseline.json](../../nk_tracking/quality_baseline.json).

* **Layer `L0` foglia (`scripts/schemas/`):** `dual_ledgers.py`, `dual_ledgers_models.py`, `handoff_contracts.py`, `nk_catalog_contracts.py`, `nk_ipc_contracts.py`, `nk_sovereign_contracts.py` e `test_grid_contracts.py`.
* **Zero duplicati e Dead-Code Purge:** Rimossi `8` simboli pubblici obsoleti; `chain_anchor`, `report_signing`, `facade_boot`, `win32_mutex` e `paths` restano unici SSOT.
* **Split `_internal/` (`<= 350` LOC):** Ogni sottomodulo rispetta `350` LOC includendo `handlers_schema.py`, `win32_job.py`, `broker_proofs.py`, `ipc_fallback.py`, `tier_ast_closure.py` e `promoter_broker_helpers.py`. Comprende inoltre `anchor_reader.py`, `session_grant_validation.py`, `commit_train_io.py`, `domain_matcher_helpers.py`, `shards_helpers.py`, `lookup_helpers.py`, `root_hygiene_helpers.py` e `cli.py`.

## 2. DAG Topologico di Kahn a `4` Layer

```mermaid
flowchart TD
    L0["L0 Schemas, Config e Hook -S"]
    L1["L1 Governance, Router, MCP e Runner NVMe"]
    L2["L2 Motori Dominio e Pentad 4+1"]
    L3["L3 Audit GT-14, Grid-7 e Quadruplo Lock"]
    L0 --> L1
    L1 --> L2
    L2 --> L3
```

| Layer | Moduli Principali | Vincolo Aciclico |
| :--- | :--- | :--- |
| `L0` | `scripts/schemas/`, `saturation_thresholds.json`, hook `python -S -B -u` | Zero import ascendenti |
| `L1` | `_internal/nk_common/`, `nk_sovereign_mcp.py`, `vibe_sprint_router.py`, `win32_2pc_engine.py` | Dipende solo da `L0` |
| `L2` | `DOM-02..DOM-05`, `Pentad Sovrana 4+1`, `11` skill (`-22.37%`), `6` foglie | Dipende da `L0..L1` |
| `L3` | `platform_runner.py --pytest-isolated`, `rsi_convergence_engine.py`, `4` lock | Verifica finale aciclica |

## 3. Heatmap Architetturale `NK Hub Generation` (`NK-GEN-7.0.0`)

| ID | Area | Architettura `1.0.0-Generation` | Beneficio Chiave |
| :--- | :--- | :--- | :--- |
| `HM-01` | Plugin `nk-gate` | Unico `hooks.json`, `mcp_config.json` `-I -S` e parità `6/6` | Zero duplicati |
| `HM-02` | Snellimento `.agents/` | Cura `-22.37%` su `11` skill, `6` agenti e `AGENTS.md` | Meno token avvio |
| `HM-03` | `nk_genome/` | `00_GENOME_INDEX.md <= 950` tok, `Pentad 4+1`, archivio pre-`5.0.0` | Taglio contesto |
| `HM-04` | `S-OMEGA v1.1` | `nk-sovereign-mcp` (`8` tool `DOM-01`), `TokenBroker`, fast-path `TIER_A` | Autonomia sicura |
| `HM-05` | Split `<= 350` LOC | Moduli `_internal/` split, purge `8` simboli, lazy CLI `2PC`/Hook | Avvio rapido |
| `HM-06` | `Grid-7` (`7/7 GREEN`) | `76` contratti `C-001..C-076` su `18` file test `G0..G6` | Copertura bilanciata |
| `HM-07` | Soglie `ACS` | Profilo `generation` (alias `carbon`): `250k/375k/480k` tok, `150/200/250` step | Più margine |
| `HM-08` | Runner & CI | `nvme_base_cache`, CI snellita (floor `>= 86.0% / >= 82.0%`), `.gitignore` | Zero crash `0xC000013A` |

## 4. Matrice RTM `GT-14`

| ID | Attore | Dominio | Permessi | Ruolo |
| :--- | :--- | :--- | :--- | :--- |
| `R-01` | Orchestrator-Direct | DOM-01 | Lettura, CLI e MCP | Instrada DAG, MCP e `2PC` |
| `R-02` | NK-Arch-Specifier | DOM-02 | RO no-MCP | Valida contratti e DAG |
| `R-03` | NK-Specifier-Agent | DOM-02 | Staging no-MCP | Spec UI e `nk_genome/` |
| `R-04` | NK-Builder-Agent | DOM-03 | Staging no-MCP | Implementa codice e test |
| `R-05` | NK-RSI-Auditor | DOM-04 | RO no-MCP | Verifica `6` Gate e RSI |
| `R-06` | NK-Security-DAST-Auditor | DOM-04 | RO no-MCP | Esegue SAST, DAST e SBFL |
| `R-07` | NK-Scribe-Agent | DOM-05 | Staging no-MCP | Memoria `3-Tier` e SSOT |
| `R-08` | Built-In browser research image | Trasversale | Sandbox nativa | Delegati solo da `DOM-01` |

Puntatori: [00_GENOME_INDEX.md](../00_GENOME_INDEX.md) e [repo_map.md](../repo_map.md).
