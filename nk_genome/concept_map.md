---
title: "Concept Map: NK Hub Generation"
version: "1.0.0-Generation"
tier: "Tier-1"
profile: "generation"
standard: "ASD-STE100"
---

# `Concept Map`: C4 `2-Tier`, `3-Lane`, `S-OMEGA v2.0` (`1.0.0-Generation`)

## 1. Architettura `C4` e Topologia `2-Tier Hub-and-Spoke`

Il solo coordinatore `DOM-01` orchestra `4` sub-agenti foglia `Single-SSOT` (`enable_subagent_tools: false`, `enable_mcp_tools: false`).
Espone `6` skill, `5` nodi `[0]..[4]`, `5` workflow (`/swarm`, `/teamwork`, `/adr`, `/rsi`, `/validate`) e `Grid-7` Schema `v4.3` (`1.208/1.208 PASS`, `98` contratti, `41.06s`).
`GT-14` separa scrittura in `.staging/lanes/<lane_id>/`, validazione `opengrep v2.2.0` e audit read-only su `3` lock `SHA-256`.

```mermaid
flowchart TD
    USR["Utente IDE (C:/Antigravity)"] -->|"3-Lane Gate"| ORCH["DOM-01 Orchestrator-Direct"]
    ORCH -->|"nk-gate -S"| GATE["nk_hook_gate + NK_Cabina v3.0"]
    ORCH -->|"9 Tool -I -S"| MCP["nk_sovereign_mcp + TokenBroker"]
    ORCH -->|"Spec staging"| WSPEC["DOM-02 NK-Specifier-Agent"]
    ORCH -->|"Build .staging/lanes/"| BLD["DOM-03 NK-Builder-Agent"]
    ORCH -->|"Grid-7 NVMe"| CLI["platform_runner + 98 Contratti"]
    CLI -->|"/validate RO"| RSI["DOM-04 NK-RSI-Auditor (TAS v7)"]
    RSI -->|"CERTIFIED"| TRAIN["Commit Train + Night-Shift Queue"]
    MCP --> TRAIN
    BLD --> TRAIN
    WSPEC --> TRAIN
    TRAIN -->|"2PC Atomic"| PROD["NK_Hub, DECISIONS.md, 3 Lock SHA-256"]
    PROD -->|"HANDOFF_V2"| SCR["DOM-05 NK-Scribe-Agent + Janitor"]
```

## 2. Bounded Context (`DOM-01..DOM-05`) e Isolamento App

| ID | Dominio | Settore | Titolare | Perimetro |
| :--- | :--- | :--- | :--- | :--- |
| BC-01 | DOM-01 | GOV_AND_ROUTING | Orchestrator-Direct | Bootstrap, `3-Lane`, `nk_night_queue.py`, `adr_engine.py`, `9` tool MCP, `2PC` |
| BC-02 | DOM-02 | IDEATION_AND_ARCH | NK-Specifier-Agent | Mode D, SCAMPER, `Pentad 4+1`, UX/UI, `Dual-Track ADR` |
| BC-03 | DOM-03 | BUILD_AND_HEAL | NK-Builder-Agent | `.staging/lanes/`, `Write-Lite Phase 1/2`, `platform_runner.py`, healing |
| BC-04 | DOM-04 | AUDIT_DAST_AND_RCA | NK-RSI-Auditor (`RO`) | `/validate` (`nk_verify_engine.py`), `opengrep v2.2.0`, DAST, SBFL, `Q_v2` |
| BC-05 | DOM-05 | MEMORY_TELEMETRY_AND_DOCS | NK-Scribe-Agent | Memoria `3-Tier`, `nk_janitor.py`, ADR chain, QBM, `nk_genome/` |

Le app utente vivono in `C:\Antigravity\NK Proget\Locale\<Nome>\` via `nk_session_bootstrap.py`.
`NK Proget/Online/` e il confine `NK_Cabina v3.0` (`ADR-0040/0045/0048/0051`) restano protetti da `nk_hook_gate.py` e `win32_2pc_engine.py`.

## 3. Protocolli Operativi (`S-OMEGA v2.0`, `Dual-Track ADR`, `Grid-7`)

1. **Autonomia `4-Tier` & Coda:** `TIER_A`, `TIER_B`, `TIER_C` e `TIER_REDLINE` convivono con `Night-Shift Queue` (`nk_night_queue.py`), pausa `TIER_C` e `9` tool in `nk_sovereign_mcp.py`.
2. **Governance `3-Lane` & ADR:** instrada `DIRECT_RO`, `FAST_LOCAL` e `ORCHESTRATED` con `DECISIONS.md` (`ADR-0001..ADR-0057`) validato in `Single-Pass` AST.
3. **Qualità AST (`0` cicli) & `nk-gate`:** `229` `.py` (`24` indicizzati) rispettano `<= 600` LOC top-level e `_internal 800/1200` (`ADR-0041`). `opengrep v2.2.0` guida l'AppSec split.
4. **Catalogo `Single-SSOT`:** `6` skill, `4` agenti, `5` workflow (`/swarm`, `/teamwork`, `/adr`, `/rsi`, `/validate`) e `2` profili (`generation`, `standard`).
5. **Suite `Grid-7` Schema `v4.3`:** `1.208/1.208 PASS` in `41.06s` NVMe (`98/98` contratti, `57` target / `62` `.py`), `92.63%` stmt, `86.72%` true-branch, `90.91%` comb (floor QBM `92.46%/86.22%/90.64%`, `density 0.4332 <= 0.45`). CI cross-OS: `<= 110.0s` Ubuntu, `<= 120.0s` Windows. Baseline in [quality_baseline.json](../nk_tracking/quality_baseline.json).
