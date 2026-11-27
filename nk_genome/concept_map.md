---
title: "Concept Map: NK Hub Generation"
version: "1.0.0-Generation"
tier: "Tier-1"
profile: "generation"
standard: "ASD-STE100"
---

# `Concept Map`: C4 `2-Tier`, `Grid-7` e `Parallel Sovereign v4` (`v1.0.0-Generation`)

## 1. Architettura `C4` e Topologia `2-Tier Hub-and-Spoke`

Il solo coordinatore `DOM-01` orchestra `6` sub-agenti foglia (`enable_subagent_tools: false`) e le deleghe built-in.
Il sistema espone `11` skill modulari JIT su `5` domini (`7` shard), `10` nodi `[0]..[9]` e suite `Grid-7` (`G0..G6`).
`GT-14` separa analisi read-only, scrittura in `.staging/lanes/<lane_id>/` e verifica tramite `gt14_evidence_pack.json` e `4` lock `SHA-256`.

```mermaid
flowchart TD
    USR["Utente IDE"] -->|"Single-Gate"| ORCH["DOM-01 Orchestrator-Direct"]
    ORCH -->|"nk-gate v4 (-S)"| GATE["ast_alias_guard + guard_helpers_v4"]
    ORCH -->|"Control Plane + lane_registry"| TRSI["scripts/tensor_rsi.py trsi1 HMAC"]
    ORCH -->|"RO GT-14"| ASPEC["DOM-02 NK-Arch-Specifier RO"]
    ORCH -->|"Spec staging"| WSPEC["DOM-02 NK-Specifier-Agent"]
    ORCH -->|"Build .staging/lanes/"| BLD["DOM-03 NK-Builder-Agent"]
    ORCH -->|"Grid-7 4 Workers NVMe"| CLI["Sonde CLI e Pytest NVMe 18 File"]
    CLI -->|"read_file"| SEC["DOM-04 NK-Security-DAST-Auditor"]
    CLI -->|"6 Gate Q_v2"| RSI["DOM-04 NK-RSI-Auditor"]
    RSI -->|"PASS"| TRAIN["Commit Train + journal_v3 HMAC-SHA256"]
    BLD --> TRAIN
    WSPEC --> TRAIN
    TRAIN -->|"lock_refreeze L1"| PROD["NK_Hub e 4 Lock SHA-256"]
    PROD -->|"NK_HandoffState"| SCR["DOM-05 NK-Scribe-Agent"]
```

## 2. Bounded Context (`DOM-01..DOM-05`) e Isolamento App

| ID | Dominio | Settore | Titolare | Perimetro |
| :--- | :--- | :--- | :--- | :--- |
| BC-01 | DOM-01 | GOV_AND_ROUTING | Orchestrator-Direct | Bootstrap, `16` shortcut, `tensor_rsi.py`, `nk-gate v4`, `Commit Train` |
| BC-02 | DOM-02 | IDEATION_AND_ARCH | Arch e Specifier | Mode D, `Pentad 4+1`, DAG Kahn, scaffolder `Locale/` |
| BC-03 | DOM-03 | BUILD_AND_HEAL | NK-Builder-Agent | Build `.staging/lanes/<lane_id>/`, `platform_runner.py`, mutation, healing |
| BC-04 | DOM-04 | AUDIT_DAST_AND_RCA | Security e RSI | SAST `L1..L3`, DAST, `lane_audit_helpers`, SBFL `<= 80` tok, Oracolo `Q_v2` |
| BC-05 | DOM-05 | MEMORY_TELEMETRY_AND_DOCS | NK-Scribe-Agent | Memoria `3-Tier`, `lane_isolation`, ACS, baseline `v2`, `nk_genome/` |

Le app utente vivono in `NK Proget/Locale/<Nome>/` (compat `NK_External_Projects/<Nome>/`) tramite `scripts/external_project_scaffolder.py`.
`NK Proget/Online/<Nome>/` resta mirror di rilascio in sola lettura bloccato da `nk-gate v4` (`guard_helpers_v4`) e `win32_2pc_engine.py`.

## 3. Protocolli Operativi (`Grid-7`, `GT-14`, `Parallel Sovereign v4`, `NVMe`)

1. **Suite Chiusa `Grid-7` (`NK-GEN-4.1.6-POST-V4-HARDENING`):** `test_grid_manifest.json` governa `7` griglie `G0..G6`, `18` file test, `138` Golden Tests e `70` contratti.
   `grid_tia.py` seleziona i test con cache AST single-parse, mentre `pytest_parallel.py` usa `4` worker NVMe default.
2. **Split `GT-14` e Guardie Anti-Bias:** Gli auditor read-only leggono `gt14_evidence_pack.json` dopo `strip_l3_persuasive_narrative` senza score storici.
   `lane_audit_helpers.py` risolve lo staging della lane e legge la telemetria sotto `FailClosedNamedMutex`.
3. **Corsie Isolate e `lane_registry`:** `parallel_cli_ops.py` gestisce `--step lane-register|lane-claim|lane-authorize-child|lane-release` senza `pydantic` top-level.
   Ogni builder scrive esclusivamente nella propria corsia `.staging/lanes/<lane_id>/` e nel piano `nk_genome/plans/<lane_id>.md`.
4. **Hardening `nk-gate v4` (`-S`) e `14` Moduli:** `ast_alias_guard.py`, `guard_helpers_v4.py` e `ast_inline_guard.py` applicano filtri `pure stdlib -S` su alias AST e corsie.
   `scripts/rsi_convergence_engine.py` certifica `CONVERGED_OPTIMAL` con `G_hard == 1`, `Q_v2 == 100.0` e baseline in [quality_baseline.json](../nk_tracking/quality_baseline.json).
5. **Commit Train, `journal_v3` e `lock_refreeze` (`L1`):** `commit_train_orchestrator.py` serializza i commit OCC via `journal_multi.py` (`PREPARED -> COMMITTED_FS -> FINALIZED`) firmato `HMAC-SHA256`.
   `lock_refreeze.py` rifirma dentro `L1` `oracle_lock.json` (`441`), `governance_lock.json` (`354`) e `tensor_rsi_lock.json` lasciando l'holdout immutabile.
6. **Isolamento `NK_HandoffState` e Baseline:** `lane_isolation.py` serializza `NKHandoffEngine v2` sotto mutex nominato `Global\NK_HandoffState`.
   `quality_baseline.json` certifica `138/138 PASS`, `14.88s`, `statement 65.83%`, `true_branch 48.46%`, `combined 60.84%` e `sast_critical_violations: 0`.
