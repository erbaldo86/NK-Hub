---
title: "Concept Map: NK Hub Generation"
version: "1.0.0-Generation"
tier: "Tier-1"
profile: "generation"
standard: "ASD-STE100"
---

# `Concept Map`: C4 `2-Tier`, `S-OMEGA v2.0` e `NK-GEN-9.1.0`

## 1. Architettura `C4` e Topologia `2-Tier Hub-and-Spoke`

Il solo coordinatore `DOM-01` orchestra `6` sub-agenti foglia (`enable_subagent_tools: false`, `enable_mcp_tools: false`).
Il sistema espone `11` skill compatte (`.agents/` `62.1 KB`), `10` nodi `[0]..[9]` e `Grid-7` (`684` test, `91` contratti).
`GT-14` separa lettura, scrittura in `.staging/lanes/<lane_id>/` e audit su `4` lock `SHA-256`.

```mermaid
flowchart TD
    USR["Utente IDE"] -->|"Single-Gate"| ORCH["DOM-01 Orchestrator-Direct"]
    ORCH -->|"nk-gate -S"| GATE["cli_dispatch + ast_alias_guard + zero-import"]
    ORCH -->|"9 Tool -I -S"| MCP["nk_sovereign_mcp + TokenBroker CAS"]
    ORCH -->|"RO GT-14"| ASPEC["DOM-02 NK-Arch-Specifier RO"]
    ORCH -->|"Spec staging"| WSPEC["DOM-02 NK-Specifier-Agent"]
    ORCH -->|"Build .staging/lanes/"| BLD["DOM-03 NK-Builder-Agent"]
    ORCH -->|"Grid-7 NVMe 7/7"| CLI["Sonde CLI e 91 Contratti"]
    CLI -->|"read_file"| SEC["DOM-04 NK-Security-DAST-Auditor"]
    CLI -->|"6 Gate Q_v2"| RSI["DOM-04 NK-RSI-Auditor"]
    RSI -->|"PASS"| TRAIN["Commit Train + journal_v3 + tier_classifier"]
    MCP --> TRAIN
    BLD --> TRAIN
    WSPEC --> TRAIN
    TRAIN -->|"lock_refreeze L1"| PROD["NK_Hub e Quadruplo Lock SHA-256"]
    PROD -->|"NK_HandoffState"| SCR["DOM-05 NK-Scribe-Agent"]
```

## 2. Bounded Context (`DOM-01..DOM-05`) e Isolamento App

| ID | Dominio | Settore | Titolare | Perimetro |
| :--- | :--- | :--- | :--- | :--- |
| BC-01 | DOM-01 | GOV_AND_ROUTING | Orchestrator-Direct | Bootstrap, `16` shortcut, `nk-sovereign-mcp` (`9` tool), `nk-gate`, `Commit Train` |
| BC-02 | DOM-02 | IDEATION_AND_ARCH | Arch e Specifier | Mode D, `Pentad 4+1`, DAG Kahn, scaffolder `Locale/` |
| BC-03 | DOM-03 | BUILD_AND_HEAL | NK-Builder-Agent | Build `.staging/lanes/`, lazy CLI, `platform_runner.py`, healing |
| BC-04 | DOM-04 | AUDIT_DAST_AND_RCA | Security e RSI | SAST `L1..L3`, `QD-INTERNAL-MAX-LOC`, DAST, `report_signing`, SBFL, `Q_v2` |
| BC-05 | DOM-05 | MEMORY_TELEMETRY_AND_DOCS | NK-Scribe-Agent | Memoria `3-Tier` (`<= 350` tok std), `lane_isolation`, ACS, baseline, `nk_genome/` |

Le app utente vivono in `NK Proget/Locale/<Nome>/` tramite `scripts/external_project_scaffolder.py`.
`NK Proget/Online/<Nome>/` resta mirror in sola lettura bloccato da `nk_hook_gate.py` e `win32_2pc_engine.py`.

## 3. Protocolli Operativi (`S-OMEGA v2.0`, `Grid-7`, `<= 350` LOC)

1. **Autonomia `4-Tier` (`S-OMEGA v2.0`):** `tier_classifier.py` distingue `TIER_A` fast-path, `TIER_B` (`TokenBroker`), `TIER_C` (`9` prove + canary un-overlaid) e `TIER_REDLINE`.
   `nk_sovereign_mcp.py` espone `9` tool MCP inclusa `nk_git_push` al solo `DOM-01` con lock CAS e circuit breaker.
2. **Hardening `nk-gate` e `FastGuard` (`-S`):** Fast-path zero-import, chiusura bypass (`env`, `bash`, `git config`, `Select-String`) e `orchestration_gate` sicuro.
   `nk_session_handoff` e `nk_acs_fastguard` gestiscono `PAUSED_COMPACT`, `--compact-checkpoint` e epoch singolo per sessione.
3. **Qualità AST (`<= 350` LOC) e `QD-INTERNAL-MAX-LOC`:** Tutti i `483` file Python (`_internal/` `<= 350` LOC) superano `ast_guard_validator.py --quality-diff` (`C_k = 0`).
4. **Snellimento `.agents/` (`62.1 KB`) e `Single-SSOT`:** `11` skill, `6` agenti in `.agents/plugins/nk-gate/agents/`, `2` regole e `nk_wave_dispatch.py` compatti preservano `6/6` parità.
5. **Suite Chiusa `Grid-7` (`7/7 GREEN`):** `test_grid_manifest.json` copre `91` contratti su `18` file suite (`684` test, `<= 28.0s` NVMe).
   I contatori live di test, copertura e tempi risiedono in [quality_baseline.json](../nk_tracking/quality_baseline.json).
