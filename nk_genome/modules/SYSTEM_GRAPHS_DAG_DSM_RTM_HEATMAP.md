# Architettura Sistemica: DSM, DAG di Kahn, Heatmap e RTM (`v1.0.0-Generation`)

## 1. Matrice DSM Aciclica (`scc_cycle_count == 0`)

`NK Hub` (`1.0.0-Generation`, `ADR-0001..ADR-0025`) mantiene il grafo Python aciclico (`scc_cycle_count == 0`) su `203` file `.py` in `scripts/`.
I moduli condividono i contratti tramite `scripts/schemas/` (`3` foglie `L0`) e `scripts/_internal/nk_common/`.
Tutti i conteggi live (`894` test su floor `>= 874`, `38.44s` non-cov / `47.34s` cov `<= 60.0s`, `92.90%` stmt, `86.54%` true_branch, `91.05%` combined) rispettano [quality_baseline.json](../../nk_tracking/quality_baseline.json).

* **Layer `L0` foglia (`scripts/schemas/`):** `__init__.py`, `nk_ipc_contracts.py` e `test_grid_contracts.py`.
* **Zero duplicati e Bonifica AST:** `command_ledger`, `nvme_storage_guards`, `paths` e `_boot` restano SSOT.
* **Split `_internal/` (`<= 600` LOC):** Ogni modulo rispetta `QD-INTERNAL-MAX-LOC` con `18` file top-level (`16` CLI, `_boot.py`, `__init__.py`).

## 2. DAG Topologico di Kahn a `4` Layer

```mermaid
flowchart TD
    L0["L0 Schemas, Config e Hook -S zero-import"]
    L1["L1 Governance, Router, ADR, MCP 9 Tool e Runner NVMe"]
    L2["L2 Motori Dominio e Pentad 4+1"]
    L3["L3 Audit GT-14, Grid-7 95 Contratti e 3 Lock"]
    L0 --> L1
    L1 --> L2
    L2 --> L3
```

| Layer | Moduli Principali | Vincolo Aciclico |
| :--- | :--- | :--- |
| `L0` | `scripts/schemas/` (`3` file), `saturation_thresholds.json`, hook `python -I -S -B -u` | Zero import ascendenti |
| `L1` | `_internal/nk_common/`, `adr_engine.py`, `nk_sovereign_mcp.py`, `vibe_sprint_router.py`, `win32_2pc_engine.py` | Dipende solo da `L0` |
| `L2` | `DOM-02..DOM-05`, `Pentad Sovrana 4+1`, `6` skill (`.agents/` `24.5 KB`), `4` foglie | Dipende solo da `L0..L1` |
| `L3` | `platform_runner.py --pytest-isolated`, `rsi_convergence_engine.py`, `3` lock | Verifica finale aciclica |

## 3. Heatmap Architetturale `NK Hub Generation` (`1.0.0-Generation`)

| ID | Area | Architettura `1.0.0-Generation` | Beneficio Chiave |
| :--- | :--- | :--- | :--- |
| `HM-01` | Plugin `nk-gate` | Unico `hooks.json`, `mcp_config.json` `-I -S` e parità `4/4` agenti | Zero duplicati |
| `HM-02` | Dieta `.agents/` | Compattazione a `24.5 KB` su `6` skill, `5` nodi `[0]..[4]`, `2` profili e `4` agenti | Taglio token avvio |
| `HM-03` | `nk_genome/` & `ADR` | `00_GENOME_INDEX.md <= 950` tok, `Pentad 4+1`, `7` shard a `0` staging, `DECISIONS.md` (`25` ADR) | Contesto pulito |
| `HM-04` | `S-OMEGA v2.0` | Matrix `4-Tier`, `3-Lane`, `9` tool MCP (`_VerifiedSourceLoader`, EX-06 `gov-seal-v1`) | Autonomia sicura |
| `HM-05` | Core `<= 600` LOC | `203` moduli `.py`, `16` CLI + `_boot.py` + `__init__.py`, `QD-INTERNAL-MAX-LOC` e fast-path `<80ms` | Avvio rapido |
| `HM-06` | `Grid-7` (`7/7` Cap `T2`) | `95/95` contratti su `57` file `.py` (`894` test, `38.44s` / `47.34s`, `92.90%` stmt, `86.54%` branch) | Zero Goodhart |
| `HM-07` | Soglie `ACS` & Memoria | `250k/375k/480k` tok (`150/200/250` step); capsula `Tier-1 <= 350` tok std/FLASH; `--preflight gc-drain` | Più margine |
| `HM-08` | NTFS `C:\Antigravity\` | `nvme_base_cache` CoW hardlink, `clean-room-install`, AppSec onesto (`G:\` DR freddo) | Zero falsi verdi |

## 4. Matrice RTM `GT-14`

| ID | Attore | Dominio | Permessi | Ruolo |
| :--- | :--- | :--- | :--- | :--- |
| `R-01` | Orchestrator-Direct | DOM-01 | Lettura, CLI e MCP | Instrada `3-Lane`, DAG, MCP e `2PC` |
| `R-02` | NK-Specifier-Agent | DOM-02 | Staging no-MCP | Discovery, `Pentad 4+1`, UX/UI e `ADR` |
| `R-03` | NK-Builder-Agent | DOM-03 | Staging no-MCP | Implementa codice, UI, Forge e test |
| `R-04` | NK-RSI-Auditor | DOM-04 | RO no-MCP | Audit SAST, DAST, SBFL, `6` Gate e RSI |
| `R-05` | NK-Scribe-Agent | DOM-05 | Staging no-MCP | Memoria `3-Tier`, `PATCH_NOTES` e SSOT |
| `R-06` | Built-In browser research image | Trasversale | Sandbox nativa | Delegati solo da `DOM-01` |

Puntatori: [00_GENOME_INDEX.md](../00_GENOME_INDEX.md) e [repo_map.md](../repo_map.md).
