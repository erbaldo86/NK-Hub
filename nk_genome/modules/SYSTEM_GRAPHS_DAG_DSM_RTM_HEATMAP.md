# Architettura Sistemica: DSM, DAG di Kahn, Heatmap e RTM (`v1.0.0-Generation`)

## 1. Matrice DSM Aciclica (`scc_cycle_count == 0`)

`NK Hub Generation` (`v1.0.0-Generation`, `NK-GEN-9.2.0-CLEAN-CHECKPOINT`) mantiene il grafo Python aciclico (`scc_cycle_count == 0`) su `483` moduli.
I moduli condividono i contratti tramite `scripts/schemas/` (`7` foglie `L0`) e `scripts/_internal/nk_common/`.
Tutti i conteggi live di test e copertura risiedono in [quality_baseline.json](../../nk_tracking/quality_baseline.json).

* **Layer `L0` foglia (`scripts/schemas/`):** `dual_ledgers.py`, `dual_ledgers_models.py`, `handoff_contracts.py`, `nk_catalog_contracts.py`, `nk_ipc_contracts.py`, `nk_sovereign_contracts.py` e `test_grid_contracts.py`.
* **Zero duplicati e Bonifica AST:** Rimossi `15` import inutilizzati in `11` moduli `_internal/` preservando Gate `G2`. `chain_anchor`, `report_signing`, `facade_boot`, `win32_mutex` e `paths` restano SSOT.
* **Split `_internal/` (`<= 350` LOC non opt-in):** Ogni modulo rispetta `QD-INTERNAL-MAX-LOC`. Include i `24` moduli estratti in Wave 2 e chiusura `_probe_*`.

## 2. DAG Topologico di Kahn a `4` Layer

```mermaid
flowchart TD
    L0["L0 Schemas, Config e Hook -S zero-import"]
    L1["L1 Governance, Router, MCP 9 Tool e Runner NVMe"]
    L2["L2 Motori Dominio e Pentad 4+1"]
    L3["L3 Audit GT-14, Grid-7 91 Contratti e Quadruplo Lock"]
    L0 --> L1
    L1 --> L2
    L2 --> L3
```

| Layer | Moduli Principali | Vincolo Aciclico |
| :--- | :--- | :--- |
| `L0` | `scripts/schemas/`, `saturation_thresholds.json`, hook `python -I -S -B -u` | Zero import ascendenti |
| `L1` | `_internal/nk_common/`, `nk_sovereign_mcp.py`, `vibe_sprint_router.py`, `win32_2pc_engine.py` | Dipende solo da `L0` |
| `L2` | `DOM-02..DOM-05`, `Pentad Sovrana 4+1`, `11` skill (`.agents/` `62.1 KB`), `6` foglie | Dipende da `L0..L1` |
| `L3` | `platform_runner.py --pytest-isolated`, `rsi_convergence_engine.py`, `4` lock | Verifica finale aciclica |

## 3. Heatmap Architetturale `NK Hub Generation` (`NK-GEN-9.2.0`)

| ID | Area | Architettura `1.0.0-Generation` | Beneficio Chiave |
| :--- | :--- | :--- | :--- |
| `HM-01` | Plugin `nk-gate` | Unico `hooks.json`, `mcp_config.json` `-I -S` e parità `6/6` | Zero duplicati |
| `HM-02` | Snellimento `.agents/` | Compattazione a `62.1 KB` (`-28.5 KB`) su `11` skill, regole e `6` agenti | Taglio token avvio |
| `HM-03` | `nk_genome/` | `00_GENOME_INDEX.md <= 950` tok, `Pentad 4+1`, `7` shard a `0` staging | Contesto pulito |
| `HM-04` | `S-OMEGA v2.0` | Matrix `4-Tier`, `9` tool MCP (`nk_git_push`), `TokenBroker` CAS e canary strict | Autonomia sicura |
| `HM-05` | Split `<= 350` LOC | `483` moduli `.py`, `QD-INTERNAL-MAX-LOC` attivo e fast-path hook | Avvio rapido |
| `HM-06` | `Grid-7` (`7/7 GREEN`) | `91/91` contratti su `18` suite (`684` test, `<= 28.0s` NVMe) | Copertura bilanciata |
| `HM-07` | Soglie `ACS` & Memoria | `250k/375k/480k` tok (`150/200/250` step); capsula `Tier-1 <= 350` tok std | Più margine |
| `HM-08` | Runner & CI | `nvme_base_cache`, CI (`== 9` tool, floor `>= 86.0% / >= 82.0%`), `.gitignore` | Zero crash `0xC000013A` |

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
