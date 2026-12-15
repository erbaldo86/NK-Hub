---
title: "Concept Map: NK Hub Generation"
version: "1.0.0-Generation"
tier: "Tier-1"
profile: "generation"
standard: "ASD-STE100"
---

# `Concept Map`: C4 `2-Tier`, `3-Lane`, `S-OMEGA v2.0` (`1.0.0-Generation`)

## 1. Architettura `C4` e Topologia `2-Tier Hub-and-Spoke`

Il solo coordinatore `DOM-01` orchestra `4` sub-agenti foglia Single-SSOT (`enable_subagent_tools: false`, `enable_mcp_tools: false`).
Il sistema espone `6` skill canoniche, `5` nodi `[0]..[4]` e `Grid-7` Schema `v4.2` (`894` test su floor `>= 874`, `95` contratti, `38.44s` non-cov / `47.34s` cov `<= 60.0s`).
`GT-14` separa lettura, scrittura in `.staging/lanes/<lane_id>/` e audit su `3` lock `SHA-256` + EX-06 `gov-seal-v1`.

```mermaid
flowchart TD
    USR["Utente IDE (C:\Antigravity)"] -->|"3-Lane Gate"| ORCH["DOM-01 Orchestrator-Direct"]
    ORCH -->|"nk-gate -S"| GATE["cli_dispatch + ast_alias_guard + zero-import"]
    ORCH -->|"9 Tool -I -S"| MCP["nk_sovereign_mcp + TokenBroker CAS"]
    ORCH -->|"Spec staging"| WSPEC["DOM-02 NK-Specifier-Agent"]
    ORCH -->|"Build .staging/lanes/"| BLD["DOM-03 NK-Builder-Agent"]
    ORCH -->|"Grid-7 NVMe 7/7"| CLI["Sonde CLI e 95 Contratti"]
    CLI -->|"read_file RO"| RSI["DOM-04 NK-RSI-Auditor (RO GT-14)"]
    RSI -->|"CERTIFIED"| TRAIN["Commit Train + journal_v3 + tier_classifier"]
    MCP --> TRAIN
    BLD --> TRAIN
    WSPEC --> TRAIN
    TRAIN -->|"lock_refreeze L1"| PROD["NK_Hub, DECISIONS.md e 3 Lock SHA-256"]
    PROD -->|"HANDOFF_V2"| SCR["DOM-05 NK-Scribe-Agent"]
```

## 2. Bounded Context (`DOM-01..DOM-05`) e Isolamento App

| ID | Dominio | Settore | Titolare | Perimetro |
| :--- | :--- | :--- | :--- | :--- |
| BC-01 | DOM-01 | GOV_AND_ROUTING | Orchestrator-Direct | Bootstrap, `16+3` shortcut, `3-Lane`, `adr_engine`, `nk-sovereign-mcp` (`9` tool), `2PC` |
| BC-02 | DOM-02 | IDEATION_AND_ARCH | NK-Specifier-Agent | Mode D, SCAMPER, `Pentad 4+1`, UX/UI, DAG Kahn, `Dual-Track ADR` |
| BC-03 | DOM-03 | BUILD_AND_HEAL | NK-Builder-Agent | Build `.staging/lanes/`, Python async, UI, `platform_runner.py`, healing |
| BC-04 | DOM-04 | AUDIT_DAST_AND_RCA | NK-RSI-Auditor (`RO`) | SAST `L1..L3`, AppSec, `<= 600` LOC, DAST, SBFL Ochiai, `6` Gate, `Q_v2` |
| BC-05 | DOM-05 | MEMORY_TELEMETRY_AND_DOCS | NK-Scribe-Agent | Memoria `3-Tier` (`<= 350` tok std/FLASH), catena ADR, ACS, baseline, `nk_genome/` |

Le app utente vivono su NTFS locale in `C:\Antigravity\NK Proget\Locale\<Nome>\` tramite `nk_session_bootstrap.py --scaffold-external`.
`NK Proget/Online/<Nome>/` resta mirror in sola lettura bloccato da `nk_hook_gate.py` e `win32_2pc_engine.py`.

## 3. Protocolli Operativi (`S-OMEGA v2.0`, `Dual-Track ADR`, `Grid-7`)

1. **Autonomia `4-Tier` (`S-OMEGA v2.0`):** `tier_classifier.py` distingue `TIER_A`, `TIER_B` (`6` prove), `TIER_C` (`9` prove, canary external/Hub) e `TIER_REDLINE`. `nk_sovereign_mcp.py` carica `_VerifiedSourceLoader` con `9` tool e sigillo EX-06 `gov-seal-v1`.
2. **Governance `3-Lane` & `Dual-Track ADR`:** instrada `DIRECT_RO`, `FAST_LOCAL` (`<= 250` LOC) e `ORCHESTRATED` (`ADR_LITE`/`ADR_COUNCIL`) con `DECISIONS.md` (`ADR-0001..ADR-0025`) validato in `Single-Pass` AST.
3. **Qualità AST (`<= 600` LOC) & `nk-gate` (`-I -S`):** i `203` `.py` superano `ast_guard_validator.py --quality-diff --audit-tests` (`C_k = 0`) con fast-path RO `<80ms`.
4. **Dieta `.agents/` (`24.5 KB`) & `Single-SSOT`:** `6` skill, `4` agenti in `.agents/plugins/nk-gate/agents/`, `2` regole e `2` profili (`generation`, `standard`).
5. **Suite Chiusa `Grid-7` Schema `v4.2` (`7/7` cap `T2`):** `test_grid_manifest.json` copre `95` contratti su `57` `.py` (`894` test certificati su floor `>= 874`, `38.44s` non-cov / `47.34s` cov `<= 60.0s`, `92.90%` stmt, `86.54%` true_branch, `91.05%` combined). Valori baseline in [quality_baseline.json](../nk_tracking/quality_baseline.json).
