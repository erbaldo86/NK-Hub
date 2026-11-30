---
title: "Concept Map: NK Hub Generation"
version: "1.0.0-Generation"
tier: "Tier-1"
profile: "generation"
standard: "ASD-STE100"
---

# `Concept Map`: C4 `2-Tier`, `S-OMEGA v1.1` e `NK-GEN-7.0.0`

## 1. Architettura `C4` e Topologia `2-Tier Hub-and-Spoke`

Il solo coordinatore `DOM-01` orchestra `6` sub-agenti foglia (`enable_subagent_tools: false`, `enable_mcp_tools: false`).
Il sistema espone `11` skill modulari JIT (`-22.37%` in `.agents/`), `10` nodi `[0]..[9]` e `Grid-7` (`76` contratti).
`GT-14` separa lettura, scrittura in `.staging/lanes/<lane_id>/` e audit su `4` lock `SHA-256`.

```mermaid
flowchart TD
    USR["Utente IDE"] -->|"Single-Gate"| ORCH["DOM-01 Orchestrator-Direct"]
    ORCH -->|"nk-gate -S"| GATE["cli_dispatch + ast_alias_guard + command_context"]
    ORCH -->|"8 Tool -I -S"| MCP["nk_sovereign_mcp + TokenBroker 6 Prove"]
    ORCH -->|"RO GT-14"| ASPEC["DOM-02 NK-Arch-Specifier RO"]
    ORCH -->|"Spec staging"| WSPEC["DOM-02 NK-Specifier-Agent"]
    ORCH -->|"Build .staging/lanes/"| BLD["DOM-03 NK-Builder-Agent"]
    ORCH -->|"Grid-7 NVMe 7/7"| CLI["Sonde CLI e 76 Contratti"]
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
| BC-01 | DOM-01 | GOV_AND_ROUTING | Orchestrator-Direct | Bootstrap, `16` shortcut, `nk-sovereign-mcp`, `nk-gate`, `Commit Train` |
| BC-02 | DOM-02 | IDEATION_AND_ARCH | Arch e Specifier | Mode D, `Pentad 4+1`, DAG Kahn, scaffolder `Locale/` |
| BC-03 | DOM-03 | BUILD_AND_HEAL | NK-Builder-Agent | Build `.staging/lanes/`, lazy CLI, `platform_runner.py`, healing |
| BC-04 | DOM-04 | AUDIT_DAST_AND_RCA | Security e RSI | SAST `L1..L3`, DAST sharded, `report_signing`, SBFL, `Q_v2` |
| BC-05 | DOM-05 | MEMORY_TELEMETRY_AND_DOCS | NK-Scribe-Agent | Memoria `3-Tier`, `lane_isolation`, ACS, baseline, `nk_genome/` |

Le app utente vivono in `NK Proget/Locale/<Nome>/` tramite `scripts/external_project_scaffolder.py`.
`NK Proget/Online/<Nome>/` resta mirror in sola lettura bloccato da `nk_hook_gate.py` e `win32_2pc_engine.py`.

## 3. Protocolli Operativi (`S-OMEGA v1.1`, `Grid-7`, `<= 350` LOC)

1. **Autonomia `3-Tier` (`S-OMEGA v1.1`):** `tier_classifier.py` e `tier_ast_closure.py` separano `TIER_A` fast-path, `TIER_B` (`TokenBroker`, `broker_proofs.py`) e `TIER_C` umano.
   `nk_sovereign_mcp.py` (`handlers_core.py`, `handlers_exec.py`, `handlers_schema.py`, `win32_job.py`) espone `8` tool al solo `DOM-01`.
2. **Hardening `nk-gate` e `FastGuard` (`-S`):** `cli_dispatch.py`, `ast_alias_guard.py`, `command_context.py`, `turbo_policy_guard.py` e `stop_evidence_cli.py` blindano hook e cap `Stop`.
   `z2_and_l0.py` e `anchor_reader.py` firmano `l0_gate_<cid>.json` e isolano `deferred_z2` post-mutex.
3. **Purge Dead-Code e Lazy CLI (`<= 350` LOC):** Rimossi `8` simboli pubblici obsoleti. Attivato lazy loading CLI su `win32_2pc_engine.py` e `nk_hook_gate.py`.
   Ogni modulo `_internal/` resta entro `350` LOC includendo `chain_anchor.py`, `session_grant_validation.py`, `commit_train_io.py`, `domain_matcher.py`, `shards.py`, `lookup.py` e `root_hygiene.py`.
4. **Snellimento `.agents/` (`-22.37%`) e Parità `6/6`:** Le `11` skill, i `6` agenti nativi, `AGENTS.md` e `root_bridge_AGENTS.md` calano del `22.37%`.
   Il plugin `nk-gate` mantiene parità `6/6` sui manifesti agente.
5. **Suite Chiusa `Grid-7` (`7/7 GREEN`):** `test_grid_manifest.json` copre `76` contratti `C-001..C-076` su `18` file test `G0..G6`.
   I contatori live di test, copertura e tempi risiedono in [quality_baseline.json](../nk_tracking/quality_baseline.json).
