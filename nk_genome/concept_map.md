---
title: "Concept Map: NK Hub Generation"
version: "1.0.0-Generation"
tier: "Tier-1"
profile: "generation"
standard: "ASD-STE100"
---

# `Concept Map`: C4 `2-Tier`, `Grid-7` e `Stress Hardening v5.1` (`v1.0.0-Generation`)

## 1. Architettura `C4` e Topologia `2-Tier Hub-and-Spoke`

Il solo coordinatore `DOM-01` orchestra `6` sub-agenti foglia (`enable_subagent_tools: false`) e le deleghe built-in.
Il sistema espone `11` skill modulari JIT su `5` domini (`7` shard), `10` nodi `[0]..[9]` e suite `Grid-7` (`G0..G6`).
`GT-14` separa analisi read-only, scrittura in `.staging/lanes/<lane_id>/` e verifica tramite `gt14_evidence_pack.json` e `4` lock `SHA-256`.

```mermaid
flowchart TD
    USR["Utente IDE"] -->|"Single-Gate"| ORCH["DOM-01 Orchestrator-Direct"]
    ORCH -->|"nk-gate v4 (-S)"| GATE["ast_alias_guard + guard_helpers_v4 + ast_inline_guard"]
    ORCH -->|"Control Plane + lane_registry"| TRSI["scripts/tensor_rsi.py trsi1 HMAC"]
    ORCH -->|"RO GT-14"| ASPEC["DOM-02 NK-Arch-Specifier RO"]
    ORCH -->|"Spec staging"| WSPEC["DOM-02 NK-Specifier-Agent"]
    ORCH -->|"Build .staging/lanes/"| BLD["DOM-03 NK-Builder-Agent"]
    ORCH -->|"Grid-7 Sharded NVMe"| CLI["Sonde CLI e Pytest NVMe 18 File"]
    CLI -->|"read_file"| SEC["DOM-04 NK-Security-DAST-Auditor"]
    CLI -->|"6 Gate Q_v2 Dual-Track"| RSI["DOM-04 NK-RSI-Auditor"]
    RSI -->|"PASS"| TRAIN["Commit Train + journal_v3 + Seqlock"]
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
| BC-04 | DOM-04 | AUDIT_DAST_AND_RCA | Security e RSI | SAST `L1..L3`, DAST sharded, `lane_audit_helpers`, SBFL `<= 80` tok, `Q_v2` |
| BC-05 | DOM-05 | MEMORY_TELEMETRY_AND_DOCS | NK-Scribe-Agent | Memoria `3-Tier`, `lane_isolation`, ACS, baseline `v2`, `nk_genome/` |

Le app utente vivono in `NK Proget/Locale/<Nome>/` (compat `NK_External_Projects/<Nome>/`) tramite `scripts/external_project_scaffolder.py`.
`NK Proget/Online/<Nome>/` resta mirror di rilascio in sola lettura bloccato da `nk-gate v4` (`guard_helpers_v4`) e `win32_2pc_engine.py`.

## 3. Protocolli Operativi (`Grid-7`, `GT-14`, `Dual-Track RSI`, `NVMe`)

1. **Suite Chiusa `Grid-7` (`NK-GEN-5.1.0-STRESS-HARDENING`):** `test_grid_manifest.json` governa `7` griglie `G0..G6`, `18` file test e `70` contratti.
   `grid_tia.py` seleziona i test con cache AST single-parse, mentre `nvme_base_cache.py` accelera i worker NVMe (`worker_budget <= 12`).
   I contatori live di test, timing e copertura risiedono in [quality_baseline.json](../nk_tracking/quality_baseline.json).
2. **Split `GT-14` e Dual-Track RSI:** Gli auditor read-only leggono `gt14_evidence_pack.json` dopo `strip_l3_persuasive_narrative` senza score storici.
   `pareto_gate.py`, `oracle_bridge.py` (`gt14`/`twin`), `diff_coverage.py` ed `ecosystem_gates_ext.py` applicano metriche Dual-Track con `q_v2 >= 100.0`.
3. **Corsie Isolate e `lane_registry`:** `parallel_cli_ops.py` e `lane_registry.py` applicano `_is_lane_expired` TTL e `verify_hmac=True` senza `pydantic` top-level.
   Ogni builder scrive nella propria corsia `.staging/lanes/<lane_id>/` e nel piano `nk_genome/plans/<lane_id>.md`.
4. **Hardening `nk-gate v4` (`-S`) e `nk_common`:** `ast_alias_guard.py`, `guard_helpers_v4.py`, `ast_inline_guard.py` e `shell_ast_paths.py` proteggono hook e path.
   `nk_common` consolida `facade_boot.py`, `win32_mutex.py`, `api_cache_helpers.py` e `paths.py`, con sottomoduli `_internal/` sotto `<= 350` LOC.
5. **Commit Train, `journal_v3`, `Seqlock` e `lock_refreeze`:** `commit_train_orchestrator.py` usa `commit_train_store.py` (`Seqlock`), `delta_regate.py` e `journal_multi.py` (`HMAC-SHA256`).
   `lock_refreeze.py` rifirma dentro `L1` [oracle_lock.json](../nk_tracking/oracle_lock.json), `governance_lock.json` e `tensor_rsi_lock.json` lasciando l'holdout immutabile.
6. **Isolamento `NK_HandoffState` e Baseline:** `lane_isolation.py` serializza `NKHandoffEngine v2` sotto mutex nominato `Global\NK_HandoffState`.
   Lo stato certificato di test, copertura e `0` violazioni `AST`/SAST risiede in [quality_baseline.json](../nk_tracking/quality_baseline.json).
